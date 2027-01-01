"""#1248: the LLM is offered only what the command routes can post, from the layouts' status and
unproven=, with no hand-kept list: tools, choices, reasons and the role table."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest

from hoi4_harness import airnavy_cmd as anc
from hoi4_harness import cmdchannel, control_profile, deskcmd, live_routes, postable, tools
from hoi4_harness.projectcmd import ProjectRoute

NAVY_STATIC = ("CNavalMissionAddRegionCommand", "CNavalMissionRemoveRegionCommand",
               "CNavalMissionSetRegionsCommand", "CSetFleetHomeBaseCommand",
               "CNavalMissionMoveCommand")


def layouts(**status):
    """A copy of the shipped layouts with the statuses given (the test sets them, so a gate PR
    flipping the shipped file changes nothing here)."""
    lay = copy.deepcopy(cmdchannel.load_layouts())
    for name, value in status.items():
        lay["commands"][name]["status"] = value
    return lay


def navy(**status):
    base = {"CNavalMissionSetTypeCommand": "confirmed", "CSetNavyEngagementCommand": "confirmed",
            "CNavyRepairModeCommand": "confirmed", **{n: "static" for n in NAVY_STATIC}}
    return layouts(**{**base, **status})


def airnavy(lay, unproven=(), domains=("air", "navy")):
    return deskcmd.AirNavyRoute("GER", lambda o, r=None: None, lambda: None, Path("x"),
                                lambda: {"GER": 5}, None, domains=domains, unproven=unproven,
                                layouts=lay)


@pytest.fixture
def clean():
    saved = (set(live_routes._COMMAND), dict(live_routes._REPLACED), dict(live_routes._VALUES))
    yield
    live_routes._COMMAND.clear()
    live_routes._COMMAND.update(saved[0])
    live_routes._REPLACED.clear()
    live_routes._REPLACED.update(saved[1])
    live_routes._VALUES.clear()
    live_routes._VALUES.update(saved[2])


def test_1248_every_action_names_its_command_and_each_command_has_a_layout():
    lay = cmdchannel.load_layouts()["commands"]
    for kind, actions in (("wing_order", anc.WING_ACTIONS), ("fleet_order", anc.FLEET_ACTIONS)):
        assert {a for (k, a) in anc.ACTION_COMMANDS if k == kind} == set(actions)
    for (kind, action), command in anc.ACTION_COMMANDS.items():
        assert (command == "") == (action == "release"), (kind, action)
        if command:
            assert lay[command]["domain"] == ("air" if kind == "wing_order" else "navy")


def test_1248_at_the_default_profile_a_fleet_order_posts_by_its_own_layouts_status():
    # #1235: the gate PR (#1239) took air and navy out of control_profile.UNPROVEN, so each
    # action posts when its own layout is confirmed and is withheld, with the reason, when not
    r = airnavy(navy())
    assert r._allowed("CNavalMissionSetTypeCommand")
    assert not r._allowed("CNavalMissionAddRegionCommand")
    assert r.offers("fleet_order")
    why = r.withheld("fleet_order")["action"]["move"]
    assert why.startswith("not proven live in this game build yet (its command, "
                          "CNavalMissionMoveCommand, is not confirmed), so it is not posted")
    assert "instead: give the task force a mission and sea regions" in why


@pytest.fixture
def lifted(monkeypatch):
    """As after the gate PR takes air and navy out of UNPROVEN."""
    monkeypatch.setattr(control_profile, "UNPROVEN", tuple(
        d for d in control_profile.UNPROVEN if d not in ("air", "navy")))


def test_1248_fleet_order_offers_only_the_actions_whose_layouts_can_post(lifted):
    r = airnavy(navy())
    assert r._allowed("CNavalMissionSetTypeCommand")
    assert not r._allowed("CNavalMissionAddRegionCommand")
    assert r.offers("fleet_order")
    held = r.withheld("fleet_order")["action"]
    assert set(held) == {"add_region", "remove_region", "set_regions", "home_base", "move"}
    assert "CNavalMissionMoveCommand" in held["move"]


def test_1248_a_kind_with_only_release_left_is_not_offered(lifted):
    r = airnavy(navy(CNavalMissionSetTypeCommand="static", CSetNavyEngagementCommand="static",
                     CNavyRepairModeCommand="static"))
    assert not r.offers("fleet_order")


def test_1248_unproven_navy_still_offers_every_action():
    r = airnavy(navy(), unproven=("navy",))
    assert r.offers("fleet_order") and r.withheld("fleet_order") == {}


def test_1248_a_domain_not_at_command_offers_nothing(lifted):
    r = airnavy(navy(), domains=("air",))
    assert not r.offers("fleet_order")


@pytest.mark.parametrize("start,attach,offered", [("static", "static", False),
                                                  ("confirmed", "confirmed", True),
                                                  ("confirmed", "static", False)])
def test_1248_projects_are_offered_only_when_their_layouts_can_post(start, attach, offered):
    lay = layouts(CStartProjectCommand=start, CAttachScientistCommand=attach)
    r = ProjectRoute("GER", lambda: None, Path("x"), lambda: {"GER": 5}, lambda: {},
                     layouts=lay)
    assert r.offers("start_special_project") is offered
    assert ProjectRoute("GER", lambda: None, Path("x"), lambda: {"GER": 5}, lambda: {},
                        layouts=layouts(CStartProjectCommand="static",
                                        CAttachScientistCommand="static"),
                        unproven=True).offers("start_special_project")


class _Off:
    def offers(self, kind):
        return False


def test_1248_a_carried_kind_that_cannot_post_is_listed_with_the_reason(clean):
    live_routes.carry_by_command(["start_special_project"])
    assert live_routes.is_live("start_special_project")
    gone = live_routes.offer_only_postable({"start_special_project": _Off(),
                                            "set_doctrine": _Off()})
    assert gone == ["start_special_project"]
    assert not live_routes.is_live("start_special_project")
    assert "not confirmed" in live_routes.hidden(["start_special_project"])["start_special_project"]


def test_1248_withheld_actions_leave_the_schema_the_check_and_the_description(clean, lifted):
    r = airnavy(navy())
    live_routes.carry_by_command(anc.ORDERS)
    live_routes.offer_only_postable({k: r for k in anc.ORDERS})
    enum = tools.order_schema("fleet_order")["properties"]["action"]["enum"]
    assert "mission" in enum and "release" in enum and "add_region" not in enum
    errors = tools.validate("fleet_order", {"action": "add_region", "task_force": 1, "region": 8})
    assert errors and "not confirmed" in errors[0]
    text = tools._description("fleet_order")
    assert "Not in this game (action add_region): not proven live in this game build yet" in text
    assert "instead: tell the game's AI where the navy fights" in text


def test_1248_the_role_table_gap_follows_the_layouts(monkeypatch):
    prof = control_profile.parse("commander")
    names = ("CCreateRaidCommand", "CExecuteRaidCommand", "CCancelRaidCommand")
    monkeypatch.setattr(postable, "layouts", lambda path=None: layouts(**{n: "static" for n in names}))
    assert prof.route_gap("raids", True) == postable.GAP
    monkeypatch.setattr(postable, "layouts",
                        lambda path=None: layouts(**{n: "confirmed" for n in names}))
    assert prof.route_gap("raids", True) == ""
    monkeypatch.setattr(postable, "layouts", lambda path=None: navy())
    assert prof.route_gap("navy", True) == ""      # #1235: navy left UNPROVEN (#1239)
    monkeypatch.setattr(control_profile, "UNPROVEN", (*control_profile.UNPROVEN, "navy"))
    assert prof.route_gap("navy", True) == postable.GAP
    monkeypatch.setattr(postable, "layouts", lambda path=None: navy(
        CNavalMissionSetTypeCommand="static", CSetNavyEngagementCommand="static",
        CNavyRepairModeCommand="static"))
    assert prof.route_gap("navy", True) == postable.GAP
    monkeypatch.undo()          # the shipped UNPROVEN and layouts: unproven=navy posts
    assert control_profile.parse("commander,unproven=navy").route_gap("navy", True) == ""
