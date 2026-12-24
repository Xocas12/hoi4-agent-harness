"""Track 8 perception: the front model and its pages, on a 3 x 4 grid front (front_fakes)."""

from __future__ import annotations

import re
from types import SimpleNamespace

from front_fakes import GridLayer, MarkFog, cond, control, fs, live, picture, regions, sid
from hoi4_harness import front_compat as FC
from hoi4_harness import front_model as FM
from hoi4_harness import front_page as FP
from hoi4_harness.pockets import Cut, Encirclement, Pocket

LAYER = GridLayer()


def _model(**kw):
    base = dict(me="SOV", layer=LAYER, regions=regions(), fog=MarkFog)
    base.update(kw)
    return FM.build(FM.FrontInputs(**base))


def test_one_sector_per_region_pairs_the_own_line_with_the_enemy_states_across():
    pic = picture(own={sid(0, 1): 4, sid(1, 1): 3, sid(2, 1): 2, sid(1, 0): 5},
                  foe={sid(0, 2): 2, sid(1, 2): 6})
    model = _model(pic=pic)
    front = model.fronts["GER"]
    by_key = {s.key: s for s in front.sectors}
    assert set(by_key) == {"GER:R1", "GER:R2", "GER:R3"}
    r2 = by_key["GER:R2"]
    assert (r2.own_states, r2.foe_states) == ([sid(1, 1)], [sid(1, 2)])
    assert (r2.own_divs, r2.foe_seen) == (3, 6)
    assert model.reserves == 5                     # the division in column 0 is behind the line
    assert model.save_date == "1941-06-22"


def test_the_enemy_total_and_the_live_state_count_pass_through_fog_and_nothing_else_does():
    MarkFog.calls.clear()
    pic = picture(own={sid(1, 1): 3}, foe={sid(1, 2): 2}, ger_total=250)
    lv = live(front=[fs(sid(1, 1), "SOV", own=3), fs(sid(1, 2), "GER", foe=37)])
    model = _model(pic=pic, live=lv)
    r2 = model.sector("GER:R2")
    assert r2.foe_live == "<fog:divisions:GER:37>"
    assert model.fronts["GER"].enemy_total == "<fog:divisions:GER:180>"   # the live war line
    assert {c[0] for c in MarkFog.calls} == {FC.FOG_DIVISIONS}
    # without Track 1's fog every foreign number is "???", never the true count
    hidden = _model(pic=pic, live=lv, fog=FC._FallbackFog)
    text = FP.lines_text(hidden) + FP.summary_text(hidden)
    assert hidden.sector("GER:R2").foe_live == "???"
    assert "37" not in text and "180" not in text and "250" not in text


def test_live_div_lines_newer_than_the_save_replace_own_counts():
    pic = picture(own={sid(1, 1): 3}, foe={})
    lv = live(date="1941-06-25", front=[fs(sid(1, 1), "SOV", own=9, own_weak=4)])
    sec = _model(pic=pic, live=lv).sector("GER:R2")
    assert (sec.own_divs, sec.own_weak, sec.source) == (9, 4, "save+live")
    older = live(date="1941-06-01", front=[fs(sid(1, 1), "SOV", own=9)])
    assert _model(pic=pic, live=older).sector("GER:R2").own_divs == 3


def test_condition_counts_weak_low_org_low_supply_cut_off_and_dig_in():
    st = sid(1, 1)
    conds = [cond(st, strength=0.4), cond(st, org=0.2), cond(st, supply=0.3), cond(st, oos=3, dig=1.0)]
    sec = _model(pic=picture(own={st: 4}, foe={}, conds=conds)).sector("GER:R2")
    assert (sec.own_weak, sec.own_low_org, sec.own_low_supply, sec.own_cut_off) == (1, 1, 1, 1)
    assert sec.dig_in == 4.0
    assert sec.suggest == "exploit" and "cut off" in sec.why


def test_two_states_lost_in_a_week_is_a_collapse_and_the_suggestion_is_hold():
    lost_a, lost_b = sid(1, 1), sid(1, 0)
    ctl = control({lost_a: "GER", lost_b: "GER"})
    lv = live(date="1941-06-25", ctl=ctl,
              changes=[("1941-06-23", lost_a, "GER", "SOV"), ("1941-06-24", lost_b, "GER", "SOV"),
                       ("1941-05-01", sid(0, 1), "GER", "SOV")])       # too old to count
    model = _model(live=lv)
    r1 = model.sector("GER:R1")                   # states 1 and 2 now face 5 and 6 across
    assert r1.own_states == [1, 2] and r1.foe_states == [3, 5, 6]
    assert r1.lost == [lost_b, lost_a] and r1.collapsing
    assert (r1.suggest, r1.why) == ("hold", "2 states lost in 7 days: hold and send reserves "
                                            "(order reserve on a state behind it)")
    assert model.sector("GER:R2") is None         # no own state left on row 2
    assert "COLLAPSING (-2 states)" in FP.summary_text(model)


def test_a_state_mostly_surrounded_reads_as_a_salient():
    # SOV holds (1,2) inside the German columns: neighbours (0,2) (2,2) (1,3) GER, (1,1) SOV
    ctl = control({sid(1, 2): "SOV"})
    model = _model(live=live(ctl=ctl))
    sec = next(s for s in model.sectors() if sid(1, 2) in s.own_states)
    assert any(r.startswith("salient: state 7 has 3 of 4") for r in sec.risk)


def test_pockets_and_cuts_become_risks_and_chances():
    enc = Encirclement(enemy_pockets=[Pocket({sid(0, 2) * 10}, 4, [sid(0, 2)])],
                       cuts=[Cut((30,), [sid(0, 2)], 5, [sid(0, 3)], 1)],
                       own_pockets=[Pocket({60}, 3, [sid(1, 1)], out_of_supply_days=4)])
    model = _model(pic=picture(own={sid(1, 1): 3, sid(0, 1): 2}, foe={sid(0, 2): 1}), enc=enc)
    r1, r2 = model.sector("GER:R1"), model.sector("GER:R2")
    assert any("would trap 5" in c for c in r1.chances) and any("enemy pocket" in c for c in r1.chances)
    assert r2.risk[0] == "CUT OFF: 3 own divisions, 4 days out of supply"
    assert model.own_pockets == ["3 divisions in state(s) 6"]


def test_odds_drive_the_suggestion_when_nothing_is_wrong():
    def odds(ratio, foe=3):
        best = SimpleNamespace(ratio=ratio)
        return SimpleNamespace(best=best)

    pic = picture(own={sid(0, 1): 5, sid(1, 1): 5, sid(2, 1): 5},
                  foe={sid(0, 2): 1, sid(1, 2): 1, sid(2, 2): 1})
    model = _model(pic=pic, odds={sid(0, 2): odds(2.5), sid(1, 2): odds(1.3), sid(2, 2): odds(0.5)})
    got = {s.key: s.suggest for s in model.sectors()}
    assert got == {"GER:R1": "push", "GER:R2": "attack", "GER:R3": "hold"}
    assert model.sector("GER:R1").odds_state == sid(0, 2)


def test_without_a_map_the_live_div_lines_still_give_a_front():
    lv = live(front=[fs(2, "SOV", own=4), fs(3, "GER", foe=5), fs(6, "SOV", own=1)])
    model = FM.build(FM.FrontInputs(me="SOV", live=lv, fog=FC._FallbackFog))
    assert {s.key for s in model.sectors()} == {"GER:S2", "GER:S6"}
    assert model.sector("GER:S2").own_divs == 4 and model.sector("GER:S2").foe_live == "???"


def test_standing_orders_show_with_their_age():
    pic = picture(own={sid(1, 1): 3}, foe={})
    model = _model(pic=pic, standing={str(sid(1, 2)): "push"}, since={str(sid(1, 2)): ["push", "1941-06-01"]})
    sec = model.sector("GER:R2")
    assert (sec.order, sec.order_days) == ("push", 21)
    assert "push (21d)" in FP.sector_row(sec)


def test_pages_fit_their_budgets_on_a_long_front():
    # 120 sectors: own states with no region map, so each is its own sector
    big = FM.FrontModel("SOV", "1941-06-22", "1941-06-22", None)
    secs = [FM.Sector(f"GER:S{i}", "GER", f"State number {i}", None, [i], [1000 + i], own_divs=i % 7,
                      foe_seen=i % 5, suggest="hold", why="odds 0.50: do not attack here")
            for i in range(120)]
    secs[3].lost = [3, 4]
    big.fronts["GER"] = FM.Front("GER", secs, enemy_total="???")
    lines, summary = FP.lines_text(big), FP.summary_text(big)
    assert len(lines) <= FP.PAGE_MAX and len(summary) <= FP.SUMMARY_MAX
    assert "folded" in lines and "COLLAPSING" in summary


def test_the_pages_register_and_render_from_a_context():
    paths = [p for p, _ in FC.PAGES]
    assert FP.SUMMARY_PATH in paths and FP.LINES_PATH in paths
    ctx = SimpleNamespace(tag="SOV", player="GER", world=None, layer=LAYER, fog=MarkFog, intel={},
                          live=live(front=[fs(sid(1, 1), "SOV", own=3)]), name_of=lambda s: f"S{s}")
    pages = FP.render_all(ctx)
    assert set(pages) == {FP.SUMMARY_PATH, FP.LINES_PATH, "fronts/GER.md"}
    assert pages[FP.SUMMARY_PATH].startswith("# Fronts\n\nFronts (save none, live 1941-06-23)")
    assert "set_front_order" in pages[FP.LINES_PATH]          # #403: a registered order kind
    # every foreign number on the page came from the fog
    for page in pages.values():
        for chunk in re.findall(r"<fog:[^>]+>", page):
            assert chunk.startswith("<fog:divisions:GER:")


def test_fog_item_names_are_track_1s_names():
    # An item fog.py does not know prints "???" even at 100% intel: every enemy division total on
    # the fronts pages would be hidden. Track 1 calls them "divisions" and "template_basic".
    assert (FC.FOG_DIVISIONS, FC.FOG_TEMPLATE) == ("divisions", "template_basic")


def test_fog_item_names_resolve_in_track_1s_fog_module():
    import importlib

    import pytest

    try:
        fog = importlib.import_module("hoi4_harness.fog")
    except ImportError:
        pytest.skip("Track 1's fog.py is not on this branch")
    assert fog.rule(FC.FOG_DIVISIONS) is not None
    assert fog.rule(FC.FOG_TEMPLATE) is not None
    assert fog.show(FC.FOG_DIVISIONS, 180, "GER", {"army": 1.0}, "1941-06-01") != FC.UNKNOWN


def test_a_reserve_posture_buffers_behind_the_line_not_on_it():
    from hoi4_harness import front_orders as FO

    model = _model(pic=picture(own={sid(1, 1): 3}, foe={sid(1, 2): 2}))
    sec = model.sector("GER:R2")
    assert sec.own_states == [sid(1, 1)]
    # column 0 is SOV's and touches no GER state: the state behind the line
    assert sec.reserve_state == sid(1, 0)
    assert FO.sector_states(sec, "reserve") == [sid(1, 0)]
    # a line one state deep: the own line state with the fewest enemies next to it
    thin = _model(pic=picture(own={sid(1, 1): 3}, foe={}),
                  live=live(ctl=control({sid(0, 0): "GER", sid(1, 0): "GER", sid(2, 0): "GER"})))
    for s in thin.sectors():
        assert s.reserve_state in s.own_states


def test_an_own_state_the_newer_live_sweep_shows_empty_counts_zero_not_the_stale_save():
    # The sweep prints a div line only for a state holding a division, and it covers every own
    # state next to an enemy-held one: an own line state missing from a complete, newer sweep
    # has no division left. The save's 10 must not stand in for it.
    pic = picture(own={sid(1, 1): 10}, foe={sid(1, 2): 3})
    lv = live(front=[fs(sid(1, 2), "GER", foe=8)])
    sec = _model(pic=pic, live=lv).sector("GER:R2")
    assert (sec.own_divs, sec.own_weak) == (0, 0)
    assert sec.source == "save+live"
    # with no live sweep, or an older one, the save's count stands
    assert _model(pic=pic).sector("GER:R2").own_divs == 10
    old = live(date="1941-06-01", front=[fs(sid(1, 2), "GER", foe=8)])
    assert _model(pic=pic, live=old).sector("GER:R2").own_divs == 10
