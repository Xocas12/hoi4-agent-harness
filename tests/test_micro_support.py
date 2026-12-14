"""Air and navy support for the front (micro/support.py)."""

from types import SimpleNamespace as NS

from hoi4_harness.micro.support import SupportPicture, air_scores, picture, plan, sea_scores


def _pic(**kw):
    base = dict(land={1: [(6, 5, "push")], 2: [(4, 4, "")], 3: [(1, 1, "")]},
                air={1: 0.5, 2: 0.2, 3: 0.9}, sea={10: (2, 5), 11: (0, 9), 12: (1, 1)},
                fighters=100, ships=20, submarines=6, main_enemy="POL")
    base.update(kw)
    return SupportPicture(**base)


def test_air_goes_where_the_front_attacks_and_where_the_enemy_holds_the_sky():
    ranked = air_scores(_pic())
    assert [r for r, _s, _w in ranked] == [1, 2, 3]
    assert ranked[0][1] == 2 * 11            # attacking doubles, contested air leaves it
    assert ranked[1][1] == 8 * 1.5           # the enemy's sky: fighters needed there
    assert ranked[2][1] == 2 * 0.5           # own sky already
    assert "1 attacking" in ranked[0][2] and "enemy air" in ranked[1][2]


def test_the_sea_between_own_ports_and_enemy_coast():
    ranked = sea_scores(_pic())
    assert [r for r, _s, _w in ranked] == [10, 12]    # 11 has no own port on it


def test_plan_orders_the_best_regions_and_hunts_the_main_enemys_convoys():
    calls = plan(_pic(), {})
    got = [(c.name, a.get("region") or a.get("id"), a.get("order") or a.get("level"))
           for c, _k, _v in calls for a in [c.arguments]]
    assert got == [("set_region_order", "1", "air_superiority"), ("set_region_order", "2", "air_superiority"),
                   ("set_region_order", "10", "dominate"), ("set_region_order", "12", "dominate"),
                   ("steer_navy", "POL", "more")]
    assert [k for _c, k, _v in calls] == ["air:1", "air:2", "sea:10", "sea:12", "raid:POL"]


def test_standing_orders_are_not_given_again_and_stale_ones_are_cleared():
    ours = {"air:1": "air_superiority", "air:7": "air_superiority", "sea:10": "dominate",
            "sea:12": "dominate", "raid:POL": "more"}
    calls = plan(_pic(), ours)
    got = [(c.arguments.get("region"), c.arguments.get("order"), k, v) for c, k, v in calls]
    assert got == [("2", "air_superiority", "air:2", "air_superiority"), ("7", "clear", "air:7", "")]


def test_a_held_region_just_past_the_cut_keeps_its_order():
    # region 3 held, ranks third of three with two places: it keeps its place over 2
    calls = plan(_pic(sea={}, submarines=0), {"air:1": "air_superiority", "air:3": "air_superiority"})
    assert calls == []


def test_no_fighters_no_ships_no_orders_and_old_ones_dropped():
    calls = plan(_pic(fighters=0, ships=0, submarines=0), {"air:1": "air_superiority", "sea:10": "dominate",
                                                           "raid:POL": "more"})
    got = [(c.name, c.arguments.get("order") or c.arguments.get("level")) for c, _k, _v in calls]
    assert got == [("set_region_order", "clear"), ("set_region_order", "clear"), ("steer_navy", "clear")]


def test_picture_reads_regions_ports_coast_and_the_main_enemy():
    # land region 1: provinces 1,2 (own 1, enemy 2); sea region 9: province 50, coast 1 (own port) and 2
    regions = {1: NS(provinces=[1, 2], sea=False, name="Land"), 9: NS(provinces=[50], sea=True, name="Sea")}
    layer = NS(adjacent={50: {1, 2}, 1: {2, 50}, 2: {1, 50}},
               states={20: NS(provinces=[2])}, state_of=lambda p: {1: 10, 2: 20}.get(p))
    owner = {1: "GER", 2: "POL"}
    world = NS(enemies=["POL"], ports={1: 5}, full=None,
               states={10: NS(owner="GER"), 20: NS(owner="POL"), 21: NS(owner="POL")},
               controller_of=lambda p, _l: owner.get(p))
    pic = NS(me="GER", world=world)
    obs = NS(sectors=[NS(state=20, own=3, foe=2)], current={})
    observer = NS(layer=layer, strategic_regions=lambda: regions, air_shares=lambda _p: {1: 0.3})
    sp = picture(observer, pic, {20: "attack"}, obs)
    assert sp.land == {1: [(3, 2, "attack")]}
    assert sp.sea == {9: (1, 1)}
    assert sp.air == {1: 0.3}
    assert sp.main_enemy == "POL"
    assert sp.names == {1: "Land", 9: "Sea"}
