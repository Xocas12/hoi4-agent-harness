"""#1274: a bomb the game has already put on a raid is written on the raid record (``nukes=``),
not in the stock the game counts. Built from V1-B's real record: USA raid 535 (nuclear_strike
from air_base 13025 with wing 521 on JAP province 1182) carried nukes=1 while ASSEMBLING on
1944-02-01 (V1B_1944-01-29), and the game's AI launched it to SUCCESS on 1944-03-08. That bomb
counts for raid 535's launch and for no other raid or plan."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import projects_raids, raid_plan
from hoi4_harness import savescan as S

V1B = Path("C:/dev/hoi4-rehearse/start-saves/v1b/V1B_1944-01-29.hoi4")

#: raid 535 as V1B_1944-01-29 writes it, with the phase moved on to PREPARED; raid 536 is the
#: same strike with no bomb on its record
RAIDS = """raids={
	countries={
		{
			tag="USA"
			raid_instance={
				{
					id={ id=535 type=84 }
					phase="PREPARED"
					type="nuclear_strike"
					target={
						province=1182
					}
					unit={
						air_wing={ id=521 type=69 }
					}
					raid_source={
						type=air_base
						province=13025
						tag="USA"
					}
					nukes=1
				}
				{
					id={ id=536 type=84 }
					phase="PREPARED"
					type="nuclear_strike"
					target={
						province=1182
					}
					unit={
						air_wing={ id=433 type=69 }
					}
					raid_source={
						type=air_base
						province=13025
						tag="USA"
					}
				}
			}
		}
	}
}
"""
TYPES = {"nuclear_strike": {"launchable": "has_war_with = FROM", "nukes": 1}}
INDEX = SimpleNamespace(states={"500": SimpleNamespace(provinces=["1182"])})


def _world(llmb: int | None):
    w = raid_plan.World("USA", enemies={"JAP"},
                        nukes={"nuclear_bomb": llmb, "thermonuclear_bomb": None},
                        states={500: ("JAP", "JAP")}, prov_ctl={})
    w.raids = raid_plan.raids_of(S.SaveScan(RAIDS))
    return w


def test_1274_the_raid_record_carries_its_bomb():
    got = {r.id: r.bombs for r in raid_plan.raids_of(S.SaveScan(RAIDS))}
    assert got == {535: 1, 536: 0}


@pytest.mark.parametrize("llmb", [0, None])
def test_1274_a_launch_with_the_bomb_on_the_raid_is_not_refused_for_bombs(llmb):
    assert raid_plan.launch({"raid": 535}, _world(llmb), TYPES, INDEX).id == 535


@pytest.mark.parametrize("llmb,why", [(0, "you have 0 in stock"), (None, "cannot read your stock")])
def test_1274_the_bomb_counts_for_its_own_raid_only(llmb, why):
    with pytest.raises(raid_plan.Refused, match=why):
        raid_plan.launch({"raid": 536}, _world(llmb), TYPES, INDEX)


def test_1274_a_bomb_on_a_raid_does_not_open_a_new_plan():
    w = _world(0)
    assert raid_plan.bomb_short(w.nukes["nuclear_bomb"], 1, "nuclear_bomb")
    assert raid_plan.bombs_to_find(w.raids[0], TYPES["nuclear_strike"]) == 0
    assert raid_plan.bombs_to_find(w.raids[1], TYPES["nuclear_strike"]) == 1


def test_1274_the_raids_view_shows_the_bomb_on_the_raid():
    view = projects_raids.raids(S.SaveScan('HOI4txt\ndate="1944.2.1.2"\n' + RAIDS), None, "USA", None)
    rows = {r["id"]: r for r in view["your_raids"]}
    assert rows[535]["bombs_on_raid"] == 1
    assert "bombs_on_raid" not in rows[536]


@pytest.mark.skipif(not V1B.exists(), reason="needs the rig's V1-B save (read only)")
def test_1274_the_real_v1b_raid_535_has_its_bomb_and_the_scan_lists_it():
    text = V1B.read_text(encoding="utf-8", errors="replace")
    r = {x.id: x for x in raid_plan.raids_of(S.SaveScan(text))}[535]
    assert (r.tag, r.type, r.phase, r.bombs) == ("USA", "nuclear_strike", "ASSEMBLING", 1)
    got = raid_plan.candidates(text, TYPES, None, ["USA"])[0]
    assert {x["raid"]: x["bombs_on_raid"] for x in got["raids"]}[535] == 1
