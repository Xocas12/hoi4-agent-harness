"""#1359: a command route refused for this game's setup says so, instead of calling a confirmed
layout unconfirmed for the build."""

from __future__ import annotations

import pytest

from hoi4_harness import cmdchannel, deskcmd

LAYOUTS = {"commands": {
    "CExecuteRaidCommand": {"status": "static", "domain": "raids"},
    "CCancelRaidCommand": {"status": "confirmed", "domain": "raids"},
    "CMoveFleetCommand": {"status": "confirmed", "domain": "navy"},
}}


def test_1359_a_static_layout_without_the_opt_in_is_switched_off_in_this_setup():
    text = cmdchannel.not_posted("CExecuteRaidCommand", "raids", layouts=LAYOUTS)
    assert text.startswith("raids orders are switched off in this setup")
    assert "not yet proven in a running game" in text
    assert "--command-route raids-unproven" in text
    assert "not confirmed for this game build" not in text


def test_1359_a_confirmed_layout_of_a_domain_still_unproven_says_it_is_confirmed():
    text = cmdchannel.not_posted("CMoveFleetCommand", "airnavy", layouts=LAYOUTS, domain="navy")
    assert text.startswith("navy orders are switched off in this setup")
    assert "CMoveFleetCommand is confirmed for this game build" in text
    assert "--command-route navy-unproven" in text


def test_1359_only_a_missing_layout_is_a_build_matter():
    assert cmdchannel.not_posted("CNoSuchCommand", "raids", layouts=LAYOUTS) == \
        "CNoSuchCommand has no command layout for this game build"


def test_1359_production_has_no_opt_in_and_does_not_name_one():
    text = cmdchannel.not_posted("CExecuteRaidCommand", "production", layouts=LAYOUTS,
                                 can_opt_in=False)
    assert "--command-route" not in text and "not yet proven" in text


def test_1359_the_raid_route_refuses_cancel_with_the_true_reason(tmp_path):
    route = deskcmd.RaidRoute("GER", lambda order, rule=None: None, lambda: None, tmp_path / "a.hoi4",
                              lambda: {}, None, unproven=False,
                              log=lambda s: None)
    # NB2's live refusal of cancel_raid 549 had the raid layout static; it is confirmed since #1225
    lay = cmdchannel.load_layouts()
    route.layouts = {**lay, "commands": {**lay["commands"], "CExecuteRaidCommand": {
        **lay["commands"]["CExecuteRaidCommand"], "status": "static"}}}
    with pytest.raises(deskcmd.NotNow) as raised:
        route._ready()
    assert str(raised.value).startswith("raids orders are switched off in this setup: "
                                        "CExecuteRaidCommand is read from the executable")
    assert "not confirmed for this game build" not in str(raised.value)
