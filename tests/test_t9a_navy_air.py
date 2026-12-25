"""Track 9a: navy and air micro. The save readers, fog-correct spotting, the navy.md / air.md pages,
the alert detectors, the orders (air_mission works now), the live ops and the mod files."""

from __future__ import annotations

import os
import re
import sys
import types
from pathlib import Path

import pytest

import hoi4_harness
from hoi4_harness import air_navy as AN
from hoi4_harness import air_page, baked, hooks, navair_links, navy_page
from hoi4_harness.modcontext import script
from hoi4_harness.world import Intel
from hoi4_harness.world_public import PublicWorld

ROOT = Path(__file__).resolve().parents[1]
GAME = Path(os.environ.get("HOI4_GAME_DIR")
            or "C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")


def _tf(tid, name, tag, loc, ships, mission=1, extra="", combat="1.1.1.1"):
    body = "".join(f"\t\t\t\t\tship={{ definition={s} organisation=40 strength=100 }}\n" for s in ships)
    return (f"\t\t\t\ttask_force={{\n\t\t\t\t\tid={{ id={tid} type=61 }}\n\t\t\t\t\tname=\"{name}\"\n"
            f"\t\t\t\t\tlast_combat_date=\"{combat}\"\n\t\t\t\t\tlocation={loc}\n"
            f"\t\t\t\t\tlogical_country=\"{tag}\"\n{body}"
            f"\t\t\t\t\tmission={{\n\t\t\t\t\t\tmission={mission}\n{extra}\t\t\t\t\t}}\n\t\t\t\t}}\n")


def _fleet(name, tfs):
    return f"\t\t\tfleet={{\n\t\t\t\tname=\"{name}\"\n" + "".join(tfs) + "\t\t\t}\n"


SPOT = "\t\t\t\t\t\tspotting_target={ id=21 type=61 }\n\t\t\t\t\t\tspotting_process=80.5\n"


def make_save(*, sov_ships=("battleship", "destroyer", "destroyer"), spot=SPOT, sov_planes=100,
              ger_fighters=300, dominance_sov="700", convoys_lost=3, combat_date="1941.4.30.6",
              contact_hours=60806040, ger_cruiser_loc=901, base_cap=200):
    sov = _fleet("Baltic Fleet", [_tf(10, "Strike Group", "SOV", 900, sov_ships, 1, spot)])
    ger = _fleet("Kriegsmarine", [
        _tf(21, "Hochseeflotte", "GER", 905, ["heavy_cruiser", "battleship"] + ["destroyer"] * 6, 2),
        _tf(22, "Kreuzer", "GER", ger_cruiser_loc, ["light_cruiser"], 2),
        _tf(23, "U-Boote", "GER", 902, ["submarine"], 3),
        _tf(24, "Far Away", "GER", 950, ["battleship"], 1)])
    return f"""HOI4txt
date="1941.5.1.12"
region={{
\t9={{
\t\tdominance={{
\t\t\tcountries={{ SOV GER }}
\t\t\tvalues={{

\t\t\t\t{{ "SOV"
 {{
\t\t\t\t\t\tcurrent={dominance_sov}
\t\t\t\t\t\ttarget=0
\t\t\t\t\t}}
}}
\t\t\t\t{{ "GER"
 {{
\t\t\t\t\t\tcurrent=300
\t\t\t\t\t}}
}}
\t\t\t}}
\t\t}}
\t}}
\t7={{
\t\tdominance={{
\t\t\tcountries={{ }}
\t\t}}
\t}}
}}
countries={{
\tSOV={{
\t\tunits={{
{sov}\t\t}}
\t}}
\tGER={{
\t\tunits={{
{ger}\t\t}}
\t}}
}}
strategic_air={{
\tair_base={{
\t\tid={{ id=40 type=65 }}
\t\tstate=219
\t\tcapacity={base_cap}
\t\tlevel=2
\t}}
\tSOV={{
\t\tair_wing_pool={{
\t\t\tdefinition=fighter
\t\t\tair_base={{ id=40 type=65 }}
\t\t\tair_wings={{
\t\t\t\tcount={sov_planes}
\t\t\t\tallow_mission_type=2053
\t\t\t\tmission={{ type=1 active=yes executing_mission=air_superiority effectiveness=0.8
\t\t\t\t\tstrategic_region=33 }}
\t\t\t\tname="1st Fighter Regiment"
\t\t\t}}
\t\t\tair_wings={{
\t\t\t\tcount=150
\t\t\t\tmission={{ type=0 active=no }}
\t\t\t\tname="Reserve Regiment"
\t\t\t}}
\t\t}}
\t\tcombat_history={{
\t\t\t33={{
\t\t\t\ttag="SOV"
\t\t\t\tenemy={{
\t\t\t\t\tid=26
\t\t\t\t\ttime={contact_hours}
\t\t\t\t\tmission=8
\t\t\t\t\tcount=95
\t\t\t\t\ttag="GER"
\t\t\t\t}}
\t\t\t\tenemy={{
\t\t\t\t\tid=27
\t\t\t\t\ttime=60700000
\t\t\t\t\tmission=1
\t\t\t\t\tcount=500
\t\t\t\t\ttag="GER"
\t\t\t\t}}
\t\t\t}}
\t\t}}
\t}}
\tGER={{
\t\tair_wing_pool={{
\t\t\tdefinition=fighter
\t\t\tair_wings={{
\t\t\t\tcount={ger_fighters}
\t\t\t\tmission={{ type=1 active=yes executing_mission=air_superiority strategic_region=33 }}
\t\t\t\tname="JG 1"
\t\t\t}}
\t\t}}
\t}}
}}
sunk_convoys_history={{
\tsunk_convoy={{
\t\tmonth=23295
\t\tconvoys={convoys_lost}
\t\tkiller_country="GER"
\t\towner="SOV"
\t}}
\tsunk_convoy={{
\t\tmonth=23295
\t\tconvoys=7
\t\tkiller_country="SOV"
\t\towner="GER"
\t}}
\tsunk_convoy={{
\t\tmonth=23295
\t\tconvoys=40
\t\tkiller_country="JAP"
\t\towner="MEX"
\t}}
}}
naval_combat_result={{
\tid={{ id=68165 type=4713 }}
\tlocation=901
\tdate="{combat_date}"
\tattacker={{
\t\tship={{
\t\t\tunique_id={{ id=1 type=51 }}
\t\t\tcached_info={{
\t\t\t\tsprite="destroyer"
\t\t\t\ttag="SOV"
\t\t\t\tsunk_by="Z1"
\t\t\t\tship="Gnevny"
\t\t\t}}
\t\t}}
\t}}
\tdefender={{
\t\tship={{
\t\t\tunique_id={{ id=2 type=51 }}
\t\t\tcached_info={{
\t\t\t\tsprite="destroyer"
\t\t\t\ttag="GER"
\t\t\t\tship="Z1"
\t\t\t}}
\t\t}}
\t}}
\tshown_to_countries={{
\t\t"SOV"
\t}}
}}
naval_combat_result={{
\tlocation=999
\tdate="1941.4.29.6"
\tattacker={{
\t\tship={{
\t\t\tcached_info={{ sprite="submarine" tag="JAP" ship="I-1" }}
\t\t}}
\t}}
\tdefender={{
\t\tship={{
\t\t\tcached_info={{ sprite="convoy" tag="MEX" sunk_by="I-1" convoy=yes }}
\t\t}}
\t}}
\tshown_to_countries={{
\t\t"JAP"
\t}}
}}
"""


PROVINCES = {900: 9, 901: 9, 902: 7, 905: 12, 950: 13}
NAMES = {9: "Gulf of Finland", 7: "Baltic Sea", 12: "Skagerrak", 13: "North Sea", 33: "Karelia"}
SEA = {9, 7, 12, 13}
WORLD = PublicWorld(relations={("war_relation", "GER", "SOV"): "1940.1.1"})


@pytest.fixture(autouse=True)
def maps(monkeypatch):
    monkeypatch.setattr(AN, "region_map", lambda index: (PROVINCES, NAMES, SEA))
    AN._PICTURE.clear()
    AN._CACHE.clear()


def ctx(text=None, intel=None, tag="SOV"):
    return navair_links.PageContext(tag=tag, player="GER", save_text=text or make_save(),
                                    public=WORLD, intel=intel or {})


@pytest.fixture
def fake_fog(monkeypatch):
    """A stand-in for Track 1's fog module: shows numbers only from 30% navy/air intel."""
    calls = []
    mod = types.ModuleType("hoi4_harness.fog")

    def allowed(item, intel):
        kind = navair_links.FOG_ITEMS[item][0]
        return intel is not None and (getattr(intel, kind) or 0) >= 0.3

    def show(item, true, tag, intel, seed):
        calls.append((item, true, tag))
        return f"~{true}" if allowed(item, intel) else "???"

    mod.allowed, mod.show = allowed, show
    monkeypatch.setitem(sys.modules, "hoi4_harness.fog", mod)
    monkeypatch.setattr(hoi4_harness, "fog", mod, raising=False)
    return calls


# --- readers --------------------------------------------------------------------------------------


def test_readers_take_what_the_save_keeps():
    text = make_save()
    assert AN.read_dominance(text) == {9: {"SOV": 700.0, "GER": 300.0}}
    assert [r["owner"] for r in AN.read_sunk_convoys(text)] == ["SOV", "GER", "MEX"]
    combats = AN.read_naval_combats(text)
    assert combats[0]["shown"] == {"SOV"} and combats[0]["attacker"][0]["sunk"]
    assert not combats[0]["defender"][0]["sunk"]
    contacts = AN.read_air_contacts(text, "SOV")
    assert contacts[33][0] == {"tag": "GER", "planes": 95, "mission": "strategic bombing",
                               "hours": 60806040}
    assert AN.read_air_contacts(text, "GER") == {}
    assert AN.read_air_bases(text) == {40: {"state": 219, "capacity": 200, "level": 2}}
    fleets = {tf["name"]: tf for tf in AN.read_fleets(text)}
    assert fleets["Strike Group"]["spotting_target"] == 21
    assert fleets["Strike Group"]["spotting_process"] == 80.5


def test_game_hours_follow_the_save_epoch():
    # 60806017 in a 1941.5.1 save is the last day of April (combat_history time=)
    assert AN.hours_date(60806017) == "1941.4.30.1"
    for date in ("1941.5.1.12", "1936.1.1.0", "1944.12.31.23"):
        assert AN.hours_date(AN.date_hours(date)) == date
    assert AN.date_hours("nonsense") is None


# --- spotting -------------------------------------------------------------------------------------


def _seen(text, friends=(), foes=("GER",)):
    data = AN.picture(text)
    return {s["id"]: s for s in AN.spotted(data, "SOV", set(friends), set(foes), PROVINCES)}


def test_spotting_levels_follow_the_defines():
    seen = _seen(make_save())
    # 21: our task force spots it at 80% -> medium; 22 shares the Gulf with us -> low;
    # 23 is a U-boat nobody spots; 24 is far away
    assert seen[21]["level"] == "medium" and seen[21]["how"] == "spotting 80%"
    assert seen[22]["level"] == "low"
    assert set(seen) == {21, 22}
    seen = _seen(make_save(spot=SPOT.replace("80.5", "100")))
    assert seen[21]["level"] == "exact"
    seen = _seen(make_save(spot=SPOT.replace("80.5", "5")))
    assert 21 not in seen
    seen = _seen(make_save(spot=SPOT.replace("id=21", "id=23").replace("80.5", "40")))
    assert seen[23]["level"] == "low"        # a submarine, but under a spotting process


def test_a_partner_spots_for_the_faction():
    text = make_save(sov_ships=(), spot="")
    assert _seen(text) == {}
    partner = make_save(spot=SPOT).replace('logical_country="SOV"', 'logical_country="MON"')
    assert 21 in _seen(partner, friends=("MON",))


def test_spot_range_contains_the_truth_and_has_the_defines_width():
    for true in (1, 8, 40, 200):
        for level, (share, min_ships, _caps) in AN.SPOT_RANGE.items():
            shown = AN.spot_range(true, level, f"seed{true}{level}")
            low, high = (int(x) for x in shown.split("-"))
            assert low <= true <= high
            assert high - low == 2 * max(round(true * share), min_ships)
    assert AN.spot_range(8, "low", "a") == AN.spot_range(8, "low", "a")
    assert AN.spot_range(8, "exact", "a") == "8"
    # medium capitals of a force under 4 ships: exact (MIN_CAPITALS overridden to 0)
    assert AN.spot_range(1, "medium", "a", capitals=True, total=3) == "1"


def test_spotted_ranges_hold_still_while_the_count_does():
    """Review of Track 9a: the range was re-seeded with the save date, so intersecting a few
    saves' ranges (each containing the truth) recovered the exact count."""
    s = {"tag": "GER", "id": 21, "level": "low", "count": 25,
         "ships": {"battleship": 2, "destroyer": 23}}
    shown = {AN.spotted_text(s, f"1941.{m}.{d}.12") for m in range(1, 7) for d in range(1, 29)}
    assert len(shown) == 1
    low, high = (int(x) for x in next(iter(shown)).split(" ships")[0].split("-"))
    assert high - low == 2 * max(round(25 * 0.10), 3) and low <= 25 <= high
    # a different true count draws again (the truth moved, so an intersection proves nothing)
    assert AN.spotted_text({**s, "count": 26}, "1941.1.1.12") is not None


def _seen_with(text, change, friends=(), foes=("GER",)):
    data = AN.picture(text)
    fleets = [dict(tf) for tf in data["fleets"]]
    for tf in fleets:
        if tf["tag"] == "SOV":
            tf.update(change)
    seen = AN.spotted({**data, "fleets": fleets}, "SOV", set(friends), set(foes), PROVINCES, SEA)
    return {s["id"]: s for s in seen}


def test_sharing_a_sea_region_is_not_detection():
    """Review of Track 9a: any friendly fleet in a region made every enemy surface force there a
    'low' spot. Only a patrol (or naval-search planes) searches a region."""
    text = make_save(spot="")
    assert _seen_with(text, {})[22]["how"] == "in a sea region we search"     # on patrol in 9
    assert 22 not in _seen_with(text, {"mission": "hold"})
    assert 22 not in _seen_with(text, {"mission": "strike force"})
    # a patrol covers the regions its mission lists, not where it happens to be
    assert 22 not in _seen_with(text, {"mission_regions": [7]})


def test_a_docked_fleet_does_not_watch_a_land_region(monkeypatch):
    provinces = {**PROVINCES, 6332: 33, 6333: 33}
    monkeypatch.setattr(AN, "region_map", lambda index: (provinces, NAMES, SEA))
    text = make_save(spot="", ger_cruiser_loc=6333).replace("location=900", "location=6332")
    data = AN.picture(text)
    seen = {s["id"] for s in AN.spotted(data, "SOV", set(), {"GER"}, provinces, SEA)}
    assert 22 not in seen


# --- pages ----------------------------------------------------------------------------------------


def test_pages_are_registered_for_the_tree():
    assert navair_links.PAGES["navy.md"] is navy_page.render
    assert navair_links.PAGES["air.md"] is air_page.render
    assert navy_page.detect in navair_links.DETECTORS and air_page.detect in navair_links.DETECTORS


def test_navy_page_shows_ours_exactly_and_theirs_through_fog():
    page = navy_page.render(ctx())
    assert "Baltic Fleet / Strike Group: 2 destroyer, 1 battleship; patrol" in page
    assert "Gulf of Finland (9): 70% (yours)" in page
    assert "1941.4: lost 3 (3 to GER); sank 7 (7 of GER)" in page
    assert "MEX" not in page and "I-1" not in page       # not our ledger, not shown to us
    assert "sunk: Gnevny" in page
    hochsee = next(line for line in page.splitlines() if line.startswith("- GER in Skagerrak"))
    assert "medium spotting" in hochsee and "heavy cruiser" not in hochsee
    assert "Hochseeflotte" not in page and "Far Away" not in page and "North Sea" not in page
    # no fog module on this branch: every foreign total is ???, never exact
    assert "- GER: ships ???, task forces ???, fleets ???" in page
    assert len(page) < navy_page.MAX_CHARS


def test_navy_page_asks_fog_for_every_foreign_number(fake_fog):
    page = navy_page.render(ctx(intel={"GER": Intel(navy=0.5)}))
    assert "- GER: ships ~11, task forces ~4, fleets ~1; by type:" in page
    assert {c[0] for c in fake_fog} == {"NAVY_SHIP_COUNT", "NAVY_TASKFORCE_COUNT", "NAVY_FLEET_COUNT",
                                        "NAVY_SHIP_TYPE_COUNT"}
    low = navy_page.render(ctx(intel={"GER": Intel(navy=0.1)}))
    assert "- GER: ships ???, task forces ???, fleets ???" in low and "by type" not in low


def test_air_page_shows_wings_bases_contacts_and_fog(fake_fog):
    page = air_page.render(ctx(intel={"GER": Intel(air=0.2)}))
    assert "Karelia (33): 100 fighter air superiority (1 wing at 80% efficiency)" in page
    assert "ENEMY's (red)" in page                     # 100 of ours against 300 of theirs
    assert "idle: 150 fighter" in page
    assert "base 40 (state 219): 250 / 200 OVERLOADED" in page
    assert "GER 95 planes on strategic bombing" in page
    assert "500" not in page                           # a contact older than 7 days
    assert "- GER: wings ???" in page and "wings by type" not in page
    assert "fighter: air superiority + interception + training" in page


# --- alerts ---------------------------------------------------------------------------------------


def test_navy_alerts_between_two_saves():
    before = ctx(make_save(spot="", ger_cruiser_loc=950))
    after = ctx(make_save(sov_ships=("battleship", "destroyer"), dominance_sov="200",
                          convoys_lost=30, combat_date="1941.5.1.6"))
    kinds = {a.kind: a for a in navy_page.detect(before, after)}
    assert set(kinds) == {"ship_lost", "naval_battle", "convoy_losses", "enemy_fleet_spotted",
                          "naval_supremacy_lost"}
    assert kinds["naval_battle"].severity == 2           # one of ours sunk
    assert kinds["convoy_losses"].severity == 2           # 27 more
    assert "70% -> 40%" in kinds["naval_supremacy_lost"].text
    assert navy_page.detect(None, after) == [] and navy_page.detect(after, after) == []


def test_alerts_read_each_save_once(monkeypatch):
    """Review of Track 9a: the picture cache kept one text, so navy and air detect each re-read
    both saves (four full parses per autosave, ~5.7 s on the real 88 MB save)."""
    reads = []
    real = AN.read_air
    monkeypatch.setattr(AN, "read_air", lambda text: reads.append(len(text)) or real(text))
    before = ctx(make_save(spot="", ger_cruiser_loc=950))
    after = ctx(make_save(sov_ships=("battleship", "destroyer"), convoys_lost=30))
    navy_page.detect(before, after)
    air_page.detect(before, after)
    assert len(reads) == 2


def test_air_alerts_between_two_saves():
    before = ctx(make_save(ger_fighters=50, contact_hours=60700001, base_cap=400))
    after = ctx(make_save(sov_planes=10, base_cap=100))
    kinds = {a.kind: a for a in air_page.detect(before, after)}
    assert set(kinds) == {"air_superiority_lost", "planes_lost", "air_base_overloaded",
                          "enemy_air_mission"}
    assert kinds["enemy_air_mission"].severity == 2       # strategic bombing
    assert air_page.detect(after, after) == []


def test_hourly_lines_become_alerts_and_news():
    line = "[12:00][1941.05.02.03] LLMB|v5|an|navy|lost|tag=SOV|ships=11|was=13"
    (alert,) = navy_page.alerts_from_line(line, "SOV", "1941.5.2.3")
    assert alert.kind == "ship_lost" and "2 ship(s)" in alert.text
    assert navy_page.alerts_from_line(line, "GER") == []
    (ctl,) = navy_page.alerts_from_line("LLMB|v5|an|navy|ctl|tag=SOV|region=9|enemy=yes", "SOV")
    assert ctl.severity == 2 and "enemy now controls sea region 9" in ctl.text
    (air,) = air_page.alerts_from_line("LLMB|v5|an|air|lost|tag=SOV|type=fighter|planes=80|was=120",
                                       "SOV")
    assert "40 fighter lost" in air.text
    hooks.load()
    assert any("ship(s) lost" in n for n in hooks.notes(line, "SOV"))
    assert hooks.notes("LLMB|v5|state|tag=SOV", "SOV") == []


# --- orders ---------------------------------------------------------------------------------------


def _order(name, **args):
    return baked._order(None, "SOV", {"name": name, "arguments": args})


def test_air_mission_works_through_the_region_weight():
    lines, cost = _order("air_mission", mission="cas", region="33", level="much_more")
    assert cost == 0.0
    assert ("clr_country_flag = llmb_steer_air_importance_33_more "
            "clr_country_flag = llmb_steer_air_importance_33_much_more "
            "clr_country_flag = llmb_air_avoid_33 "
            "set_country_flag = llmb_steer_air_importance_33_much_more") in lines[0]
    assert "|name=air_mission|id=33|mission=cas|level=much_more" in lines[0]
    lines, _ = _order("air_mission", mission="naval_strike", region="9", level="avoid")
    assert "set_country_flag = llmb_air_avoid_9 " in lines[0]
    lines, _ = _order("air_mission", mission="air_superiority", region="9")   # level defaults more
    assert "set_country_flag = llmb_steer_air_importance_9_more " in lines[0]
    lines, _ = _order("air_mission", mission="recon", region="9", level="clear")
    assert "set_country_flag" not in lines[0]


@pytest.mark.parametrize("args,why", [
    ({"mission": "strategic_bombing", "region": "9"}, "is a sea region"),
    ({"mission": "port_strike", "region": "33"}, "is land"),
    ({"mission": "training", "region": "33"}, "trains idle wings"),
    ({"mission": "cas", "region": "Narnia"}, "not a strategic region id"),   # a name resolves (#349)
    ({"mission": "cas", "region": "33", "level": "lots"}, "level is one of"),
])
def test_air_mission_refuses_what_the_ai_cannot_be_told(args, why):
    with pytest.raises(baked.PlanError, match=why):
        _order("air_mission", **args)


def test_coast_defense_reflexes_and_blockade_compile():
    lines, _ = _order("coast_defense", region="9", level="more")
    assert "set_country_flag = llmb_navy_coast_9_more " in lines[0]
    with pytest.raises(baked.PlanError, match="not a sea region"):
        _order("coast_defense", region="33", level="more")
    lines, _ = _order("navy_reflex", kind="contest", region="9", on=True)
    assert ("set_country_flag = llmb_navy_reflex_contest_9 set_country_flag = "
            "llmb_navy_reflex_watch_9") in lines[0]
    lines, _ = _order("navy_reflex", kind="convoy_escort", on=False)
    assert lines[0].startswith("clr_country_flag = llmb_navy_reflex_convoy_escort ")
    with pytest.raises(baked.PlanError, match="kind is one of"):
        _order("navy_reflex", kind="panic")
    with pytest.raises(baked.PlanError, match="does not blockade itself"):
        _order("naval_blockade", target="SOV", region="9", level="more")


def _flags(effect: str, verb: str) -> set[str]:
    return set(re.findall(rf"{verb}_country_flag = (\w+)", effect))


def test_disarming_a_reflex_clears_what_it_raised():
    """Review of Track 9a: disarming navy_reflex left escort_up and the convoy escort 'more' (or
    contest's dominance 'much_more') on with nothing left to clear them."""
    off = AN.reflex_effect({"kind": "convoy_escort", "on": False}, None)
    assert _flags(off, "clr") == {"llmb_navy_reflex_convoy_escort", AN.ESCORT_UP}
    off = AN.reflex_effect({"kind": "contest", "region": "9", "on": False}, None)
    assert _flags(off, "clr") >= {"llmb_navy_reflex_contest_9", AN.contest_up_flag("9")}
    off = AN.reflex_effect({"kind": "watch", "region": "9", "on": False}, None)
    assert AN.contest_up_flag("9") in _flags(off, "clr")          # contest runs only under a watch
    assert "llmb_navy_enemy_ctl_9" in _flags(off, "clr")


def test_reflexes_never_touch_the_models_order_flags():
    """The reflexes raise their own blocks; the model's convoy_escort and steer_navy flags are its
    own (a reflex firing used to clear a model-issued 'less' and its 'off' a model-issued 'more')."""
    from hoi4_harness import steering

    hourly = navy_page.hourly_effect(["9", "16"])
    touched = _flags(hourly, "set") | _flags(hourly, "clr")
    model = {AN.flag("mission", "convoy_escort", lv) for lv in AN.THRESHOLD}
    model |= {steering.flag("navy", "dominance", r, lv) for r in ("9", "16")
              for lv in ("less", "more", "much_more")}
    assert not touched & model
    assert AN.ESCORT_UP in touched and AN.contest_up_flag("9") in touched
    # the raise has a block of its own, and contest clears when the enemy loses the region
    static = AN.navy_static(["9", "16"])
    assert re.search(rf"(?m)^{AN.ESCORT_UP} = \{{", static)
    assert "type = naval_dominance id = 9 value = 100" in static
    assert re.search(r"has_country_flag = llmb_navy_reflex_contest_up_9 "
                     r"NOT = \{ has_enemy_naval_control = 9 \} \}\n"
                     r"\t\t\tclr_country_flag = llmb_navy_reflex_contest_up_9", hourly)


def test_live_ops_use_the_plan_bodies():
    names = {op.name for op in AN.LIVE_OPS}
    assert names == {"an_naval_mission_priority", "an_naval_invasion_priority",
                     "an_invasion_sea_control", "an_coast_defense", "an_air_mission", "an_navy_reflex"}
    op = next(o for o in AN.LIVE_OPS if o.name == "an_air_mission")
    args = {"mission": "cas", "region": "33", "level": "more"}
    try:
        AN.bind_index(object())
        assert op.effect_body("SOV", args) == " ".join(AN.compile_order("air_mission", args, "SOV"))
    finally:
        AN.bind_index(None)
    assert op.args_schema["properties"]["mission"]["enum"] == list(AN.AIR_ORDER_MISSIONS)
    for o in AN.LIVE_OPS:
        assert o.args_schema["type"] == "object"


# --- mod files ------------------------------------------------------------------------------------


def _committed(rel: str) -> str:
    return (ROOT / "mod" / "llm_bridge" / rel).read_text(encoding="utf-8")


def test_every_flag_an_order_sets_has_a_block_or_a_reader():
    navy = _committed(AN.NAVY_STATIC)
    air = _committed(AN.AIR_STATIC)
    steer = _committed("common/ai_strategy/llm_bridge_steer_regions.txt")
    hourly = _committed(AN.NAVY_HOURLY)
    blocks = set(re.findall(r"(?m)^(llmb_\w+) = \{", navy + air + steer))
    for mission in AN.NAVAL_THRESHOLD_IDS:
        for level in AN.THRESHOLD:
            assert AN.flag("mission", mission, level) in blocks
    for rid in ("9", "16"):       # sea regions of the 1.20 map
        assert AN.flag("coast", rid, "more") in blocks
        assert AN.air_flag(rid, "avoid") in blocks
        assert AN.air_flag(rid, "more") in blocks and AN.air_flag(rid, "much_more") in blocks
        assert f"has_country_flag = {AN.reflex_flag('watch', rid)}" in hourly
        assert f"has_country_flag = {AN.reflex_flag('contest', rid)}" in hourly
    assert "has_country_flag = llmb_navy_reflex_convoy_escort" in hourly


@pytest.mark.parametrize("rel", ["common/ai_strategy/llm_bridge_navy_steer.txt",
                                 "common/ai_strategy/llm_bridge_air_regions.txt",
                                 "common/scripted_effects/llm_bridge_navy.txt",
                                 "common/scripted_effects/llm_bridge_air.txt"])
def test_mod_files_parse(rel):
    text = _committed(rel)
    tree = script.parse(text)
    assert text.count("{") == text.count("}") and tree
    assert all(key and key.startswith("llm") for key, _op, _value in tree)


def test_the_hourly_effects_define_the_names_track_5_calls():
    assert re.search(r"(?m)^llm_bridge_navy_hourly = \{", _committed(AN.NAVY_HOURLY))
    assert re.search(r"(?m)^llm_bridge_air_hourly = \{", _committed(AN.AIR_HOURLY))
    assert _committed(AN.AIR_HOURLY) == air_page.hourly_effect()


def test_air_sensors_read_airframe_archetypes():
    """Review of Track 9a: num_deployed_planes_with_type@fighter/cas/... named type tokens, but the
    variable takes an equipment name (every vanilla use passes an airframe archetype), so the
    per-type sensors would read 0 and never fire."""
    hourly = _committed(AN.AIR_HOURLY)
    used = set(re.findall(r"num_deployed_planes_with_type@(\w+)", hourly))
    assert used == set(air_page.SENSOR_TYPES.values())
    assert not used & {"fighter", "cas", "naval_bomber", "tactical_bomber", "strategic_bomber"}
    equipment = GAME / "common" / "units" / "equipment"
    if not equipment.is_dir():
        pytest.skip("game not installed")
    defined = set()
    for path in equipment.glob("*.txt"):
        defined |= set(re.findall(r"(?m)^\t(\w+) = \{", path.read_text(encoding="utf-8", errors="replace")))
    assert used <= defined, used - defined


def _keys(nodes, out):
    for key, _op, value in nodes:
        if key:
            out.add(key)
        if isinstance(value, list):
            _keys(value, out)
    return out


@pytest.mark.skipif(not (GAME / "documentation").is_dir(), reason="game documentation not installed")
def test_every_effect_and_trigger_is_documented():
    """The spy-capture class of bug: a token the game does not know is ignored silently."""
    docs = GAME / "documentation"
    known = set()
    for name in ("effects_documentation.md", "triggers_documentation.md"):
        known |= set(re.findall(r"(?m)^## (\S+)$", (docs / name).read_text(encoding="utf-8")))
    known = {k.lower() for k in known}
    allowed_structure = {"limit", "llm_bridge_navy_hourly", "llm_bridge_air_hourly",
                         "llm_bridge_is_harness", "enable", "abort", "ai_strategy", "type", "id",
                         "value", "target_country"}
    dyn = (docs / "dynamic_variables_documentation.md").read_text(encoding="utf-8")
    for rel in (AN.NAVY_HOURLY, AN.AIR_HOURLY, AN.NAVY_STATIC, AN.AIR_STATIC):
        keys = _keys(script.parse(_committed(rel)), set())
        for key in keys:
            if key.startswith("llmb_") or key in allowed_structure:
                continue
            if key.split("@")[0].startswith(("llmb_",)):
                continue
            assert key.lower() in known, f"{rel}: {key} is not in the game's documentation"
        for var in set(re.findall(r"= (num_\w+)", _committed(rel))):
            assert f"### {var}" in dyn, f"{rel}: {var} is not a documented variable"
    strategy_docs = (GAME / "common/ai_strategy/_documentation.md").read_text(encoding="utf-8")
    for token in ("naval_mission_threshold", "naval_invasion_focus", "naval_invasion_dominance_weight",
                  "naval_dominance",
                  "naval_invasion_support_priority", "coast_defense", "naval_blockade",
                  "strategic_air_importance"):
        assert token in strategy_docs or (GAME / "common/ai_strategy/ENG.txt").read_text(
            encoding="utf-8", errors="replace").count(token)


@pytest.mark.skipif(not (GAME / "map" / "strategicregions").is_dir(), reason="game not installed")
def test_committed_static_files_match_the_installed_playset():
    from hoi4_harness.identifiers import Playset

    playset = Playset.from_paths(GAME)
    for rel, text in AN.static_files(playset).items():
        assert _committed(rel) == text, f"{rel} is stale: regenerate with air_navy.write_static"


def test_fog_items_cite_real_define_lines():
    defines = GAME / "common" / "defines" / "00_defines.lua"
    if not defines.is_file():
        pytest.skip("game not installed")
    lines = defines.read_text(encoding="utf-8", errors="replace").splitlines()
    for item, (_kind, where) in navair_links.FOG_ITEMS.items():
        first = int(re.search(r":(\d+)", where).group(1))
        assert item in lines[first - 1], f"{item}: 00_defines.lua:{first} is {lines[first - 1]!r}"


@pytest.mark.parametrize("name,args", [
    ("an_naval_mission_priority", {"mission": "convoy_escort", "level": "more"}),
    ("an_naval_invasion_priority", {"level": "more", "region": "16"}),
    ("an_invasion_sea_control", {"level": "more"}),
    ("an_coast_defense", {"region": "16", "level": "more"}),
    ("an_air_mission", {"mission": "air_superiority", "region": "16", "level": "much_more"}),
    ("an_air_mission", {"mission": "cas", "region": "2", "level": "avoid"}),
    ("an_navy_reflex", {"kind": "contest", "region": "16", "on": True}),
])
def test_a_live_op_body_parses_and_switches_only_blocks_the_mod_has(monkeypatch, name, args):
    """What Track 5's dispatch runs for one mailbox op: valid script whose flags all exist."""
    monkeypatch.setattr(AN, "region_map", lambda index: ({}, {}, {9, 16}))
    op = next(o for o in AN.LIVE_OPS if o.name == name)
    monkeypatch.setattr(AN, "_LIVE_INDEX", [object()])
    body = op.effect_body("SOV", args)
    assert script.parse(body) and body.count("{") == body.count("}")
    shipped = (_committed(AN.NAVY_STATIC) + _committed(AN.AIR_STATIC)
               + _committed("common/ai_strategy/llm_bridge_steer_regions.txt")
               + _committed(AN.NAVY_HOURLY))
    for flag in re.findall(r"set_country_flag = (\w+)", body):
        assert re.search(rf"\b{flag}\b", shipped), f"{name}: {flag} switches nothing in the mod"
    assert '|an|order|tag=[THIS.GetTag]|name=' in body


def test_a_live_op_naming_a_region_is_refused_without_a_bound_map(monkeypatch):
    """Review of Track 9a: with no index bound, a live air_mission cas over the Gulf of Finland
    (a sea region) was accepted unchecked. Now it is refused until the map is bound."""
    op = next(o for o in AN.LIVE_OPS if o.name == "an_air_mission")
    with pytest.raises(hooks.OrderError, match="bind_index"):
        op.effect_body("SOV", {"mission": "cas", "region": "9"})
    monkeypatch.setattr(AN, "region_map", lambda index: ({}, {}, set()))   # bound, map unreadable
    monkeypatch.setattr(AN, "_LIVE_INDEX", [object()])
    with pytest.raises(hooks.OrderError, match="bind_index"):
        op.effect_body("SOV", {"mission": "cas", "region": "9"})
    # an op without a region needs no map
    sea = next(o for o in AN.LIVE_OPS if o.name == "an_invasion_sea_control")
    assert "llmb_navy_invsea_all_more" in sea.effect_body("SOV", {"level": "more"})


def test_bound_index_makes_live_ops_check_the_region_kind(monkeypatch):
    op = next(o for o in AN.LIVE_OPS if o.name == "an_air_mission")
    try:
        AN.bind_index(object())
        with pytest.raises(hooks.OrderError, match="is a sea region"):
            op.effect_body("SOV", {"mission": "cas", "region": "9"})
    finally:
        AN.bind_index(None)
