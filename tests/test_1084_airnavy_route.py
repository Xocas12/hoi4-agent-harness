"""#1084: wing_order and fleet_order through the command DLL (deskcmd.AirNavyRoute), refused from
the save where the air and navy screens would refuse, paired with agreeing steering, and held as
standing orders against the game's AI with a bounded number of re-posts."""

import copy
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import airnavy_cmd as anc
from hoi4_harness import cmdchannel, deskcmd, hooks
from hoi4_harness import control_profile as CP


def save(date="1941.6.1.12", mission=1, region=7, period=2, tf_mission=8, regions=""):
    return f"""HOI4txt
date="{date}"
strategic_air={{
\tair_base={{
\t\tid={{ id=4 type=65 }}
\t\tstate=64
\t\tcapacity=200
\t\tcountries={{
\t\t\tcountry="GER"
\t\t}}
\t}}
\tair_base={{
\t\tid={{ id=9 type=65 }}
\t\tstate=65
\t\tcapacity=100
\t\tcountries={{
\t\t\tcountry="GER"
\t\t}}
\t}}
\tair_base={{
\t\tid={{ id=12 type=65 }}
\t\tstate=6
\t\tcapacity=100
\t\tcountries={{
\t\t\tcountry="FRA"
\t\t}}
\t}}
\tGER={{
\t\tair_wing_pool={{
\t\t\tid={{ id=65376 type=4713 }}
\t\t\tdefinition=fighter
\t\t\tair_base={{ id=4 type=65 }}
\t\t\tair_wings={{
\t\t\t\tid={{ id=28 type=69 }}
\t\t\t\tcount=100
\t\t\t\tmission={{
\t\t\t\t\ttype={mission}
\t\t\t\t\tperiod={period}
\t\t\t\t\tstrategic_region={region}
\t\t\t\t}}
\t\t\t\tname="JG 54"
\t\t\t\tallow_mission_type=2053
\t\t\t}}
\t\t}}
\t}}
\tFRA={{
\t\tair_wing_pool={{
\t\t\tdefinition=fighter
\t\t\tair_base={{ id=12 type=65 }}
\t\t\tair_wings={{
\t\t\t\tid={{ id=99 type=69 }}
\t\t\t\tcount=50
\t\t\t\tallow_mission_type=5
\t\t\t}}
\t\t}}
\t}}
}}
countries={{
\tGER={{
\t\tnavy={{
\t\t\tfleet={{
\t\t\t\tid={{ id=7157 type=61 }}
\t\t\t\tname="Flotta 4"
\t\t\t\ttask_force={{
\t\t\t\t\tid={{ id=7156 type=61 }}
\t\t\t\t\tname="Reserve fleet 1"
\t\t\t\t\tlocation=241
\t\t\t\t\tlogical_country="GER"
\t\t\t\t\tmission={{
\t\t\t\t\t\tmission={tf_mission}
\t\t\t\t\t\taccessible_regions={{ {regions} }}
\t\t\t\t\t\tnavy_engagement_rule=2
\t\t\t\t\t}}
\t\t\t\t\trepair_mode=3
\t\t\t\t}}
\t\t\t\thome_base=241
\t\t\t}}
\t\t}}
\t}}
}}
"""


def test_1084_the_world_reads_wings_bases_and_task_forces_of_the_country():
    w = anc.world(save(), "GER")
    assert set(w.wings) == {28} and w.wings[28].base == 4 and w.wings[28].region == 7
    assert w.wings[28].allowed == 2053 and w.wings[28].planes == 100
    assert w.usable_bases == {4, 9} and 12 in w.bases
    t = w.task_forces[7156]
    assert (t.fleet, t.mission, t.engagement, t.repair, t.home) == (7157, 8, 2, 3, 241)
    assert w.hour is not None


@pytest.mark.parametrize("args, why", [
    ({"action": "mission", "wing": 99, "mission": "interception"}, "not one of yours"),
    ({"action": "mission", "wing": 28, "mission": "strategic_bombing"}, "cannot fly"),
    ({"action": "mission", "wing": 28, "mission": "sightsee"}, "not 'sightsee'"),
    ({"action": "rebase", "wing": 28, "base": 12}, "not one you may use"),
    ({"action": "rebase", "wing": 28, "base": 4}, "already at air base 4"),
    ({"action": "rebase", "wing": 28, "base": 77}, "no air base 77"),
    ({"action": "period", "wing": 28, "period": "dusk"}, "period is one of"),
    ({"action": "split", "wing": 28, "planes": 100}, "between 1 and 99"),
    ({"action": "fly", "wing": 28}, "action is one of"),
])
def test_1084_wing_orders_the_air_screen_would_not_offer_are_refused(args, why):
    with pytest.raises(anc.Refused, match=why):
        anc.plan_wing(args, anc.world(save(), "GER"))


def test_1084_a_sea_mission_over_land_is_refused(monkeypatch):
    monkeypatch.setattr(anc.an, "region_map", lambda index: ({}, {7: "Germany"}, {50}))
    w = anc.world(save(), "GER")
    w.wings[28].allowed = 0
    with pytest.raises(anc.Refused, match="flown over the sea; region 7 is land"):
        anc.plan_wing({"action": "mission", "wing": 28, "mission": "naval_strike"}, w)
    w.wings[28].mission = 2                                          # CAS: flown over land
    with pytest.raises(anc.Refused, match="flies close air support, which region 50"):
        anc.plan_wing({"action": "region", "wing": 28, "region": 50}, w)
    with pytest.raises(anc.Refused, match="region 7 is land"):
        anc.plan_fleet({"action": "add_region", "task_force": 7156, "region": 7}, w)


def test_1084_fleet_orders_are_refused_for_another_countrys_task_force_or_a_bad_mission():
    w = anc.world(save(), "GER")
    with pytest.raises(anc.Refused, match="not one of yours"):
        anc.plan_fleet({"action": "mission", "task_force": 1, "mission": "patrol"}, w)
    with pytest.raises(anc.Refused, match="mission is one of"):
        anc.plan_fleet({"action": "mission", "task_force": 7156, "mission": "sightsee"}, w)


def test_1084_plans_carry_the_layouts_values_and_the_agreeing_steering():
    w = anc.world(save(), "GER")
    p = anc.plan_wing({"action": "mission", "wings": [28], "mission": "interception"}, w)
    assert (p.command, p.values["mission"], p.values["wing_id"]) == \
        ("CStratAirSetMissionCommand", 4, [28])
    assert p.steer == {"name": "air_mission", "arguments": {
        "region": "7", "mission": "interception", "level": "more"}}
    p = anc.plan_fleet({"action": "mission", "task_force": 7156, "mission": "patrol"}, w)
    assert (p.command, p.values["mission"]) == ("CNavalMissionSetTypeCommand", 1)
    assert p.steer == {"name": "naval_mission_priority",
                       "arguments": {"mission": "patrol", "level": "more"}}
    p = anc.plan_fleet({"action": "home_base", "task_force": 7156, "province": 241}, w)
    assert p.values == {"tf_id": 7157, "naval_base": 241, "move": 0}   # the fleet, not the task force
    for p in (anc.plan_wing({"action": "rebase", "wing": 28, "base": 9}, w),
              anc.plan_fleet({"action": "add_region", "task_force": 7156, "region": 50},
                             anc.world(save(tf_mission=1), "GER"))):   # not in reserve (#1585)
        cmdchannel.recipe_for(p.command, allow_static=True, class_tests=True, **p.values)


def test_1084_the_orders_compile_only_for_a_tag_with_the_route():
    hooks.load()
    anc.ROUTED.discard("GER")
    with pytest.raises(hooks.OrderError, match="carried only by the command DLL"):
        hooks.ORDERS["wing_order"].fn({"action": "mission"}, "GER", None)
    anc.ROUTED.add("GER")
    try:
        assert hooks.ORDERS["fleet_order"].fn({"action": "mission"}, "GER", None)
    finally:
        anc.ROUTED.discard("GER")


class Channel:
    def __init__(self, posted=True):
        self.recipes, self.posted = [], posted

    def class_tests_on(self):
        return True

    def post_wait(self, recipe, s):
        self.recipes.append(recipe)
        return SimpleNamespace(posted=self.posted, refused=None, __bool__=lambda: True)


def route(texts, mod_calls, **kw):
    ch = Channel()
    r = deskcmd.AirNavyRoute("GER", lambda order, rule=None: mod_calls.append(order)
                             or SimpleNamespace(ok=True), lambda: ch, Path("x"),
                             lambda: {"GER": 5}, None, unproven=("air", "navy"), **kw)
    it = iter(texts)
    r._save = lambda channel: next(it)            # noqa: SLF001 - the save the game would write
    return r, ch


def test_1084_the_route_posts_reads_back_and_steers():
    mod = []
    r, ch = route([save(), save(mission=4)], mod)
    got = r({"name": "wing_order", "arguments": {"action": "mission", "wing": 28,
                                                  "mission": "interception"}})
    # #1557: the answer does not wait for a save: the standing pass reads the order back from
    # the next one, and the LLM hears of it again only when that save does not show the order
    assert got.ok and "it is read back from the next save" in got.text and "air_mission" in got.text
    assert ch.recipes[0].ctor_rva == 0x19d8150
    assert mod == [{"name": "air_mission", "arguments": {
        "region": "7", "mission": "interception", "level": "more"}}]
    assert ("wing", 28, "mission") in r.book.claims
    assert r.keep() == ["wing_order wing(s) [28] on interception: the save of 1941.6.1.12 shows it"]
    assert r.take_news() == [] and r.keep() == []


def test_1084_the_route_refuses_without_posting_and_stays_off_for_unproven_layouts():
    mod = []
    r, ch = route([save()], mod)
    got = r({"name": "wing_order", "arguments": {"action": "mission", "wing": 99,
                                                  "mission": "interception"}})
    assert not got.ok and "not one of yours" in got.text and ch.recipes == []
    # #1235: air and navy have left control_profile.UNPROVEN, so a confirmed layout posts
    # (test_1235_navy_evidence); a static one still waits, and the LLM is told why and what it can
    # do instead. The move, confirmed in P11b (#1460), is set static here to show it.
    lay = copy.deepcopy(cmdchannel.load_layouts())
    lay["commands"]["CNavalMissionMoveCommand"]["status"] = "static"
    off = deskcmd.AirNavyRoute("GER", lambda o, r=None: None, lambda: Channel(), Path("x"),
                               lambda: {}, None, unproven=(), layouts=lay)
    off._save = lambda channel: save()            # noqa: SLF001
    got = off({"name": "fleet_order", "arguments": {"action": "move", "task_force": 7156,
                                                     "province": 2382}})
    assert not got.ok and "not yet proven in a running game" in got.text
    assert "instead: give the task force a mission and sea regions" in got.text
    assert off.withheld("fleet_order")["action"]["move"].endswith(
        "and the game moves it there, or tell the game's AI where the navy fights "
        "(set_region_order, steer_navy)")


def test_1084_a_standing_order_is_posted_again_once_per_cycle_and_dropped_after_three_undos():
    book = anc.Standing()
    w = anc.world(save(), "GER")
    plan = anc.plan_wing({"action": "mission", "wing": 28, "mission": "interception"}, w)
    start = w.hour
    book.claim(plan, start)

    def at(hours, mission):
        x = anc.world(save(mission=mission), "GER")
        x.hour = start + hours
        return x

    assert book.review(at(12, 1)) == []            # not shown yet: maybe still in flight
    assert book.review(at(30, 4)) == []            # holding
    assert book.text() == ["wing(s) [28] on interception: holding"]
    assert book.review(at(50, 1)) == []            # undone, but inside the AI cycle of the post
    due = book.review(at(100, 1))
    assert [c.undone for c in due] == [1] and due[0].values["wing_id"] == [28]
    assert book.review(at(150, 1)) == []           # once per cycle
    assert [c.undone for c in book.review(at(200, 1))] == [2]
    assert book.review(at(300, 1)) == []           # the third undo drops it
    assert book.claims == {}
    assert "does not hold" in book.take_notes()[0]


def test_1084_keep_reposts_what_the_ai_undid():
    mod = []
    r, ch = route([save(), save(mission=4), save(mission=1)], mod, keep_every_s=0)
    r({"name": "wing_order", "arguments": {"action": "mission", "wing": 28,
                                            "mission": "interception"}})
    assert len(r.keep()) == 1                      # read back: the save shows it, and it holds
    claim = r.book.claims[("wing", 28, "mission")]
    assert claim.held
    claim.posted_hour -= 200
    lines = r.keep()
    assert lines and "posted again" in lines[0] and len(ch.recipes) == 2


def test_1084_air_and_navy_take_command_and_the_prompt_says_unconfirmed_layouts_do_not_post(
        monkeypatch):
    from hoi4_harness import postable
    from test_892_route_in_force_prompt import _all_static

    shipped = postable.layouts()
    monkeypatch.setattr(postable, "layouts", lambda path=None: _all_static())   # #1248
    p = CP.parse("commander")
    assert {"wing_order", "fleet_order"} <= p.offered_kinds()
    assert "air" in p.route_words() and "navy" in p.route_words()
    assert "air-unproven" in CP.parse("commander,unproven=air").route_words()
    line = next(x for x in p.prompt_text(dll=True).splitlines() if "(air=command)" in x)
    # #1235: air has left UNPROVEN; its layouts are posted by their own status, so with every
    # layout static the prompt says nothing is posted, and with the shipped ones it does not
    assert "not confirmed" in line
    monkeypatch.setattr(postable, "layouts", lambda path=None: shipped)
    line = next(x for x in p.prompt_text(dll=True).splitlines() if "(air=command)" in x)
    assert "not confirmed" not in line and "wing_order" in line
    assert "wing_order" not in CP.parse("standard").offered_kinds()


def test_1084_the_view_says_what_to_choose_and_the_standing_orders():
    ctx = SimpleNamespace(tag="GER", index=None, text=lambda: save())
    anc.ROUTED.add("GER")
    r, _ch = route([save(), save(mission=4)], [])
    anc.BOOKS["GER"] = r
    try:
        r({"name": "wing_order", "arguments": {"action": "mission", "wing": 28,
                                                "mission": "interception"}})
        out = anc.command_view(ctx, None)
    finally:
        anc.ROUTED.discard("GER")
        anc.BOOKS.pop("GER", None)
    assert out["wings"][0].startswith("wing 28 'JG 54': 100 fighter, base 4")
    assert "can_fly" in out["wings"][0] and "choose" in out
    assert out["air_bases_you_may_use"][0].startswith("base 4 state 64")
    assert out["task_forces"][0].startswith("task force 7156 'Reserve fleet 1' (fleet 7157")
    assert out["standing_orders"] == ["wing(s) [28] on interception: not shown yet"]


BENCH = Path("C:/dev/hoi4-rehearse/micro/bench/ger_1942-micro-s1/end.hoi4")


@pytest.mark.skipif(not BENCH.exists(), reason="no rig bench save here")
def test_1084_a_real_1942_save_reads_germanys_wings_and_task_forces():
    w = anc.world(BENCH.read_text(encoding="utf-8", errors="replace"), "GER")
    assert len(w.wings) >= 5 and len(w.task_forces) >= 5
    assert all(x.base in w.usable_bases for x in w.wings.values())
    assert w.task_forces[7156].fleet == 7157


def test_1084_a_region_order_is_followed_by_the_mission_it_resets():
    """P1b: EnableMission applied the region and reset the wing's mission to 0. Until that is
    understood, the route posts SetMission with the wing's mission right after it."""
    mod = []
    r, ch = route([save(mission=4), save(mission=4, region=8)], mod)
    got = r({"name": "wing_order", "arguments": {"action": "region", "wing": 28, "region": 8}})
    assert got.ok, got.text
    assert [x.ctor_rva for x in ch.recipes][:2] == [0x19d7ff0, 0x19d8150]
    assert "the mission was set again after the region" in got.text
