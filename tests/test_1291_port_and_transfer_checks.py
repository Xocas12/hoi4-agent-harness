"""#1291: two orders the game's own check lets through, so our check has to stop them. The game
takes home_base to any province that exists (SetFleetHomeBase, 0x13f7f80): P10N based two task
forces at sea province 8504. And it refuses cancel_rebase without saying why when no transfer is
under way (0xfe6a80), which our planner did not check at all."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoi4_harness import airnavy_cmd as anc

INDEX = SimpleNamespace(states={
    "1": SimpleNamespace(provinces=["241", "242"]),     # GER's: a port at 241, none at 242
    "2": SimpleNamespace(provinces=["3552"]),           # ITA's (GER's faction)
    "3": SimpleNamespace(provinces=["1903"]),           # SPR's (not in it)
    "4": SimpleNamespace(provinces=["777"]),            # GER's state, port occupied by ENG
})


def world(**over) -> anc.World:
    w = anc.World(
        task_forces={585: anc.TaskForce(585, 5790, "TF 1", "Flotta 5", 0, [], 2542, 241, 1, 5)},
        naval_bases={241: 10, 3552: 5, 1903: 3, 777: 2},
        states={1: ("GER", ""), 2: ("ITA", ""), 3: ("SPR", ""), 4: ("GER", "")},
        prov_ctl={777: "ENG"}, friends={"GER", "ITA"})
    for k, v in over.items():
        setattr(w, k, v)
    return w


def home(w, province):
    return anc.plan_fleet({"action": "home_base", "task_force": 585, "province": province}, w,
                          INDEX)


def test_1291_home_base_refuses_a_province_with_no_naval_base():
    for province in (8504, 242):                         # a sea province; land with no port
        with pytest.raises(anc.Refused, match=f"province {province} has no naval base"):
            home(world(), province)


def test_1291_home_base_refuses_a_port_held_by_someone_else():
    with pytest.raises(anc.Refused, match="held by SPR, not by you or your faction"):
        home(world(), 1903)
    with pytest.raises(anc.Refused, match="held by ENG"):    # the province's own controller
        home(world(), 777)


def test_1291_home_base_takes_my_port_and_my_faction_s():
    assert home(world(), 241).values["naval_base"] == 241
    assert home(world(), 3552).values["naval_base"] == 3552


def test_1291_home_base_with_nothing_known_does_not_refuse():
    assert home(world(naval_bases={}), 8504).values["naval_base"] == 8504


SAVE = """date="1941.1.20.12"
strategic_air={{
\tair_base={{
\t\tid={{ id=4 type=65 }}
\t\tstate=1
\t\tcountries={{
\t\t\tcountry="GER"
\t\t}}
\t}}
\tGER={{
\t\tair_wing_pool={{
\t\t\tdefinition=fighter
\t\t\tair_base={{ id=4 type=65 }}
\t\t\tair_wings={{
\t\t\t\tid={{ id=28 type=69 }}
\t\t\t\tcount=100
\t\t\t\tname="JG 54"
{transfer}\t\t\t}}
\t\t}}
\t}}
}}
"""


def cancel(transfer: str):
    w = anc.world(SAVE.format(transfer=transfer), "GER")
    return anc.plan_wing({"action": "cancel_rebase", "wing": 28}, w)


def test_1291_cancel_rebase_refused_with_no_transfer_under_way():
    with pytest.raises(anc.Refused, match="wing 28 is not being transferred"):
        cancel("")


def test_1291_cancel_rebase_refused_once_already_cancelled():
    with pytest.raises(anc.Refused, match="not being transferred"):
        cancel("\t\t\t\ttransferring_to=141\n\t\t\t\ttransfer_progress=0.2\n"
               "\t\t\t\ttransfer_cancelled=yes\n")


def test_1291_cancel_rebase_posted_while_a_transfer_is_under_way():
    plan = cancel("\t\t\t\ttransferring_to=141\n\t\t\t\ttransfer_progress=0.2\n"
                  "\t\t\t\ttransfer_cancelled=no\n")
    assert plan.command == "CStratAirCancelTransferCommand"


def test_1235_transferring_to_is_the_state_of_the_base_not_the_base():
    """P10R3: wing 6 rebased to base 199 showed transferring_to=171, base 199's state. The world
    gives the base back (here: base 4 sits in state 1), so a step that compares it with the base
    it ordered is right; a state with no base we know stays as the state."""
    def transferring(to):
        text = SAVE.format(transfer=f"\t\t\t\ttransferring_to={to}\n\t\t\t\ttransfer_progress=3\n")
        return anc.world(text, "GER").wings[28].transferring
    assert transferring(1) == 4
    assert transferring(77) == 77


@pytest.mark.parametrize("action,region", [("add_region", 206), ("set_regions", 206),
                                           ("remove_region", 173)])
def test_1235_region_orders_name_the_fleet_not_the_task_force(action, region):
    """P10R3: every region post naming task force 585 was refused with no reason, the control
    (taking 206 out of task force 590, which held it) too. Their check casts the handle to CFleet
    (0xc77610), so the order names the task force's fleet."""
    w = world()
    w.task_forces[585].regions = [173]
    plan = anc.plan_fleet({"action": action, "task_force": 585, "region": region}, w, INDEX)
    assert plan.values["tf_id"] == 5790


FLEET_SAVE = """date="1941.1.21.1"
navy={
\tfleet={
\t\tid={ id=5950 type=61 }
\t\tname="German Reich Flotta 1"
\t\ttask_force={
\t\t\tid={ id=590 type=61 }
\t\t\tname="German Reich Task force 6"
\t\t\tlocation=2431
\t\t\tlogical_country="GER"
\t\t\tmission={
\t\t\t\tmission=1
\t\t\t\taccessible_regions_range=2500
\t\t\t\taccessible_regions_in_fleet={ no no }
\t\t\t}
\t\t}
\t\tstrategic_region={ 174 206 }
\t\thome_base=1130
\t}
}
"""


def test_1235_the_mission_area_is_the_fleets_even_out_of_reach():
    """P10R4: fleet 5950, rebased by the AI to 1130, took set_regions 206 and add_region 174
    (strategic_region={ 174 206 }), but its task forces list no accessible_regions (out of
    reach of the new home), and the world read the area as empty."""
    t = anc.world(FLEET_SAVE, "GER").task_forces[590]
    assert sorted(t.regions) == [174, 206]
    assert t.fleet == 5950 and t.home == 1130


def test_1235_a_cancelled_rebase_holds_the_wing_from_the_game_ai():
    """P10R4: after the cancel the game's AI sent wing 6 on its own transfer (to base 229) within
    two days, undoing the choice as it would a player's. The cancel now holds the wing: the AI
    filter lists it, and nothing is posted again."""
    plan = cancel("\t\t\t\ttransferring_to=141\n\t\t\t\ttransfer_progress=0.2\n"
                  "\t\t\t\ttransfer_cancelled=no\n")
    assert plan.kind == "wing" and plan.ids == (28,) and plan.check[0] == "held"
    book = anc.Standing()
    book.claim(plan, 100)
    claim = book.claims[("wing", 28, "held")]
    assert claim.held and "cancelled" in claim.what
