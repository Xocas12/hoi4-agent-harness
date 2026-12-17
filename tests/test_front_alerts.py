"""Track 8 reaction: front alerts between two looks, on the grid front (front_fakes)."""

from __future__ import annotations

from front_fakes import GridLayer, MarkFog, control, live, picture, regions, sid
from hoi4_harness import front_alerts as FA
from hoi4_harness import front_compat as FC
from hoi4_harness import front_model as FM
from hoi4_harness.pockets import Encirclement, Pocket

LAYER = GridLayer()


def _m(**kw):
    base = dict(me="SOV", layer=LAYER, regions=regions(), fog=MarkFog)
    base.update(kw)
    return FM.build(FM.FrontInputs(**base))


def _kinds(alerts):
    return sorted((a.kind, a.severity) for a in alerts)


def test_one_state_lost_on_the_line_is_severity_one_and_a_state_behind_it_a_breakthrough():
    before = _m(live=live())
    lost = sid(1, 1)                                     # on the line
    one = _m(live=live(ctl=control({lost: "GER"}), changes=[("1941-06-23", lost, "GER", "SOV")]))
    got = FA.detect_losses(before, one)
    assert ("state_lost", 1) in _kinds(got)
    assert all(a.tag == "SOV" and a.game_date == "1941-06-23" for a in got)
    deep = sid(1, 0)                                     # behind the line at the last look
    two = _m(live=live(ctl=control({lost: "GER", deep: "GER"}),
                       changes=[("1941-06-23", lost, "GER", "SOV"), ("1941-06-23", deep, "GER", "SOV")]))
    got = FA.detect_losses(before, two)
    assert ("breakthrough", 2) in _kinds(got)
    assert any("behind the line fell" in a.text for a in got if a.kind == "breakthrough")


def test_the_same_fact_does_not_alert_twice():
    lost = sid(1, 1)
    now = _m(live=live(ctl=control({lost: "GER"}), changes=[("1941-06-23", lost, "GER", "SOV")]))
    assert FA.detect_all(now, now) == []


def test_a_sector_losing_most_of_its_divisions_is_collapsing():
    before = _m(pic=picture(own={sid(1, 1): 10, sid(0, 1): 2}, foe={}))
    after = _m(pic=picture(own={sid(1, 1): 3, sid(0, 1): 2}, foe={}))
    got = FA.detect_collapse(before, after)
    assert ("sector_collapsing", 3) in _kinds(got)
    assert "10 -> 3" in next(a.text for a in got if a.kind == "sector_collapsing")
    assert ("army_collapsing", 3) in _kinds(got)                 # 12 -> 5 on all fronts


def test_an_enemy_build_up_counts_only_divisions_seen_across_the_line():
    before = _m(pic=picture(own={sid(1, 1): 4}, foe={sid(1, 2): 3}))
    after = _m(pic=picture(own={sid(1, 1): 4}, foe={sid(1, 2): 9}))
    got = FA.detect_offensive(before, after)
    assert _kinds(got) == [("enemy_offensive", 2)]
    assert "3 -> 9 GER divisions seen" in got[0].text


def test_own_divisions_cut_off_wake_at_severity_three():
    pic = picture(own={sid(1, 1): 3}, foe={})
    before = _m(pic=pic)
    enc = Encirclement(own_pockets=[Pocket({60}, 3, [sid(1, 1)], out_of_supply_days=2)])
    after = _m(pic=pic, enc=enc)
    got = FA.detect_pockets(before, after)
    assert _kinds(got) == [("pocket_forming", 3)]
    assert got[0].key == "front:pocket:GER:R2:CUT OFF"


def test_detectors_register_and_run_through_the_shared_list():
    assert set(FA.DETECTORS) <= set(FC._LOCAL_DETECTORS)
    before = _m(pic=picture(own={sid(1, 1): 10}, foe={}))
    after = _m(pic=picture(own={sid(1, 1): 2}, foe={}))
    got = FC.run_detectors(before, after)
    assert {a.kind for a in got} >= {"sector_collapsing", "army_collapsing"}


def test_alert_text_never_carries_the_live_whole_state_count():
    from front_fakes import fs

    before = _m(pic=picture(own={sid(1, 1): 10}, foe={}), live=live(front=[fs(sid(1, 2), "GER", foe=41)]))
    after = _m(pic=picture(own={sid(1, 1): 2}, foe={}),
               live=live(front=[fs(sid(1, 2), "GER", foe=77)], seq=2), fog=FC._FallbackFog)
    for alert in FA.detect_all(before, after):
        assert "77" not in alert.text and "41" not in alert.text


def test_a_front_that_ends_in_victory_or_peace_is_not_an_army_collapse():
    before = _m(pic=picture(own={sid(1, 1): 10, sid(0, 1): 2}, foe={}))
    won = picture(own={sid(1, 1): 10, sid(0, 1): 2}, foe={})
    won.world.countries["GER"].capitulated = True
    got = FA.detect_collapse(before, _m(pic=won))
    assert "army_collapsing" not in {a.kind for a in got}
    assert _kinds(got) == [("front_closed", 1)]
    assert "GER" in got[0].text and got[0].key == "front:closed:GER"
    peace = picture(own={sid(1, 1): 10, sid(0, 1): 2}, foe={})
    peace.world.enemies = set()
    got = FA.detect_collapse(before, _m(pic=peace))
    assert _kinds(got) == [("front_closed", 1)]
    # a front still at war that lost its divisions is still a collapse
    after = _m(pic=picture(own={sid(1, 1): 3, sid(0, 1): 2}, foe={}))
    assert ("army_collapsing", 3) in _kinds(FA.detect_collapse(before, after))
