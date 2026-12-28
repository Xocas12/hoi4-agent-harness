"""#1218: raids and nuclear strikes on by default once launch and the raid AI hold passed live.
The evidence check fails until the rig pass's lines are filled in, so this cannot merge before
the pass."""

from __future__ import annotations

from pathlib import Path

from hoi4_harness import cmdchannel
from hoi4_harness import control_profile as CP

ROOT = Path(__file__).resolve().parents[1]
LAY = cmdchannel.load_layouts()


def test_1218_launch_and_the_raid_ai_hold_are_confirmed_with_the_rig_pass():
    launch, hold = LAY["commands"]["CExecuteRaidCommand"], LAY["call_holds"]["raids"]
    for what in (launch, hold):
        assert what["status"] == "confirmed"
        assert "Confirmed in the rig on" in what["evidence"]
        assert "TO FILL" not in what["evidence"], "fill in the rig pass's evidence first"


def test_1218_the_default_profile_posts_raids_with_no_unproven_word():
    assert "raids" not in CP.UNPROVEN and "raids" in CP.PROVEN
    commander = CP.resolve(environ={})
    assert commander.level("raids") == CP.COMMAND
    assert commander.route_gap("raids", dll=True) == ""
    assert CP.DOMAINS["raids"].does[CP.COMMAND] in commander.prompt_text(dll=True)
    r = cmdchannel.recipe_for("CExecuteRaidCommand", raid_type=84, raid_id=442)
    assert r.ctor_rva == 0x1bcccd0
    h = cmdchannel.call_hold("raids", 5, 180)
    assert h.flags == cmdchannel.FLAG_CALL_HOLD


def test_1218_an_older_spec_naming_unproven_raids_is_still_taken():
    assert "raids" in CP.parse("commander,unproven=raids").unproven


def test_1218_the_raid_ai_hold_is_registered_for_every_country_raiding_by_command():
    text = (ROOT / "src/hoi4_harness/cli.py").read_text(encoding="utf-8")
    at = text.find("deskcmd.RAID_HOLDS[tag.upper()] = route.keep_hold")
    assert at > 0
    assert 'if unproven["raids"]:' not in text[at - 400:at]
