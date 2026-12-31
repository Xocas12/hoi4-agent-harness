"""#1284: the raids view lists every base a country can launch from, and names the target's holder
for a raid the save has not yet given a victim. Uses the #1023 fixture save and index, and V1-B's
real save when the rig is present (USA's Iwo Jima base, state 645, level 3)."""

from __future__ import annotations

from pathlib import Path

import pytest

from hoi4_harness import projects_raids, raid_plan
from test_1023_raid_orders import ctx, index  # noqa: F401 - the fixture

V1B = Path("C:/dev/hoi4-rehearse/start-saves/v1b/V1B_1944-01-29.hoi4")
INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")


def test_1284_bases_come_grouped_by_level_with_the_count(index):  # noqa: F811
    bases = projects_raids.raids_view(ctx(index), "nuclear_strike")["your_sources"]["air_base"]
    assert bases == {"count": 2, "states_by_level": {"3": [1], "1": [3]}}


def test_1284_a_raid_in_preparation_names_its_targets_holder(index):  # noqa: F811
    rows = {700: ("GER", "facility_strike", "PREPARED", "", "", 22)}
    out = projects_raids.raids_view(ctx(index, rows=rows), None)
    mine = {r["id"]: r for r in out["your_raids"]}
    assert mine[700]["victim"] == "ENG" and "holder now" in mine[700]["victim_is"]
    strip = " ".join(out.get("alert_strip") or [])
    assert "facility_strike against ENG (province 22, id 700)" in strip
    assert "None" not in strip


def test_1284_an_ended_raid_keeps_the_saves_victim(index):  # noqa: F811
    out = projects_raids.raids_view(ctx(index), None)
    mine = {r["id"]: r for r in out["your_raids"]}
    assert mine[503]["victim"] == "SWE" and "victim_is" not in mine[503]


@pytest.mark.skipif(not (V1B.exists() and INSTALL.exists()), reason="needs the rig's V1-B save")
def test_1284_usas_iwo_jima_base_is_listed_in_the_real_save():
    from hoi4_harness import baked

    idx = baked.offline_channel(INSTALL, "USA").index
    types, _ = projects_raids._raid_defs(idx)  # noqa: SLF001
    w = raid_plan.world(V1B.read_text(encoding="utf-8", errors="replace"), "USA")
    bases = raid_plan.sources(types["nuclear_strike"], w, idx)["air_base"]
    assert 645 in bases["states_by_level"]["3"]
    assert bases["count"] == sum(len(v) for v in bases["states_by_level"].values()) > 20
