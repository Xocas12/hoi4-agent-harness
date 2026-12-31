"""#1305: a raid that has not ended never drops out of the raids view or the rig's scan. The
fixtures are USA's raid records from nuke option A's saves (livechecks/NA): A3_1 (1944-03-13,
raid 535 IN_PROGRESS after our launch) and A3_2 (1944-03-14, 535 ENDED). USA has 16 raids
there, three PREPARED and one under way. The old view kept the last 15 in save order: with a few
more ended raids after them (``_more_ended``) it lost all four."""

from __future__ import annotations

from pathlib import Path

import pytest

from hoi4_harness import projects_raids, raid_plan
from hoi4_harness import savescan as S

DATA = Path(__file__).parent / "data"
A3_1 = (DATA / "raids_1305_A3_1.txt").read_text(encoding="utf-8")
A3_2 = (DATA / "raids_1305_A3_2.txt").read_text(encoding="utf-8")


def _view(text):
    return projects_raids.raids(S.SaveScan(text), None, "USA", None)


def _more_ended(text: str, n: int) -> str:
    """``text`` with ``n`` copies of raid 529 (ENDED) appended after the others, new ids."""
    start = text.index("\t\t\t\t{\n\t\t\t\t\tid={ id=529 type=84 }")
    end = text.index("\n\t\t\t\t}\n", start) + len("\n\t\t\t\t}\n")
    record = text[start:end]
    tail = text.index("\t\t\t}\n\t\t}\n\t}\n}")
    copies = "".join(record.replace("id=529 type=84", f"id={600 + k} type=84") for k in range(n))
    return text[:tail] + copies + text[tail:]


LIVE = {532: "PREPARED", 534: "PREPARED", 535: "IN_PROGRESS"}


def test_1305_every_raid_not_ended_stays_in_the_view():
    rows = {r["id"]: r["phase"] for r in _view(A3_1)["your_raids"]}
    assert len(rows) == 15 and {k: v for k, v in rows.items() if v != "ENDED"} == LIVE
    crowded = {r["id"]: r["phase"] for r in _view(_more_ended(A3_1, 15))["your_raids"]}
    assert len(crowded) == 15 and {k: v for k, v in crowded.items() if v != "ENDED"} == LIVE
    assert 614 in crowded and 600 not in crowded            # the newest ended fill the rest
    after = {r["id"]: r["phase"] for r in _view(A3_2)["your_raids"]}
    assert after[535] == "ENDED"


def test_1305_the_rest_are_the_newest_ended_raids_in_save_order():
    rows = [{"id": i, "phase": "ENDED"} for i in range(20)]
    rows[2]["phase"] = "PREPARING"
    kept = projects_raids._keep_live(rows, 5)  # noqa: SLF001
    assert [r["id"] for r in kept] == [2, 16, 17, 18, 19]
    assert projects_raids._keep_live(rows[:3], 15) == rows[:3]  # noqa: SLF001


def test_1305_the_scan_lists_a_raid_under_way():
    types = {"nuclear_strike": {"launchable": "has_war_with = FROM", "nukes": 1},
             "facility_strike": {"launchable": "has_war_with = FROM"}}
    got = raid_plan.candidates(A3_1, types, None, ["USA"])[0]
    phases = {r["raid"]: r["phase"] for r in got["raids"]}
    assert phases == {532: "PREPARED", 534: "PREPARED", 535: "IN_PROGRESS"}
    assert 535 not in {r["raid"] for r in raid_plan.candidates(A3_2, types, None, ["USA"])[0]["raids"]}


INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")


@pytest.mark.skipif(not INSTALL.exists(), reason="needs the game's localisation")
def test_1305_the_strip_names_each_type_once():
    from hoi4_harness import baked

    index = baked.offline_channel(INSTALL, "USA").index
    screen = {"types_with_a_unit_of_yours": [{"id": "mega_gun_emplacement_strike"},
                                             {"id": "mega_gun_emplacement_strike_no_bba"},
                                             {"id": "oilfield_raid"}]}
    strip = projects_raids.raid_strip(index, screen, [])[0]
    assert strip.count("Mega-Gun Emplacement Strike") == 1 and "Oil Field Raid" in strip
