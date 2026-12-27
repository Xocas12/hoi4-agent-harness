"""#1114: the raid create and cancel layouts are confirmed on the P1 rig run; launch is not."""
from hoi4_harness import cmdchannel, control_profile

CMDS = cmdchannel.load_layouts()["commands"]
NUKE = dict(country=5, raid_type="nuclear_strike", target="province", target_id=9904,
            source="air_base", source_province=11751, air_wing=(69, 864))


def test_1114_create_and_cancel_are_confirmed_with_the_p1_evidence():
    create, cancel = CMDS["CCreateRaidCommand"], CMDS["CCancelRaidCommand"]
    assert create["status"] == "confirmed" and cancel["status"] == "confirmed"
    assert "raid 469 ASSEMBLING" in create["evidence"] and "27.4 -> 2.4" in create["evidence"]
    assert "raid 466 ENDED, CANCELED" in cancel["evidence"]
    assert "not refunded" in cancel["evidence"]


def test_1114_launch_stays_static():
    assert CMDS["CExecuteRaidCommand"]["status"] == "static"


def test_1114_recipe_for_builds_create_and_cancel_and_still_refuses_launch():
    c = cmdchannel.recipe_for("CCancelRaidCommand", raid_type=84, raid_id=442)
    assert c.ctor_rva == 0x1bccb10
    r = cmdchannel.recipe_for("CCreateRaidCommand", **NUKE)
    assert r.flags == cmdchannel.FLAG_RAID
    try:
        cmdchannel.recipe_for("CExecuteRaidCommand", raid_type=84, raid_id=442)
    except ValueError as e:
        assert "static, not confirmed" in str(e)
    else:
        raise AssertionError("launch was built without allow_static")


def test_1114_raids_stay_unproven_so_nothing_is_posted_by_default():
    assert "raids" in control_profile.UNPROVEN
