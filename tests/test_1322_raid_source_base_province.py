"""#1322: a raid from an air base or rocket site names the province under the building's map
position, as the game's own AI does; the state's lowest province left USA raid 549 (V1-B option B,
Sicily: 1009, its air base on 1156) assembling for 19 days, and nothing said so. Uses the #1023
fixture: state 1's air base stands on province 12, not its lowest (11)."""

from __future__ import annotations

from pathlib import Path

import pytest

from hoi4_harness import projects_raids, raid_plan
from hoi4_harness.identifiers import IdentifierIndex, Playset
from test_1023_raid_orders import FILES, Game, index, make_save, order, route, write_raid_map  # noqa: F401

INSTALL = Path(r"C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
HEAD = '\t\t\ttag="GER"\n\t\t\tpriority=1\n\t\t\traid_instance={\n'


def _index(root: Path, bases=None, with_map=True):
    for rel, text in FILES.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    if with_map:
        write_raid_map(root, bases)
    return IdentifierIndex.build(Playset.from_paths(root))


def _with_raid(text: str, rid: int, source_province: int, wing: int = 30, kind: str = "air_base",
               date: str | None = None) -> str:
    record = (f"\t\t\t\t{{\n\t\t\t\t\tid={{ id={rid} type=84 }}\n\t\t\t\t\tphase=\"ASSEMBLING\"\n"
              "\t\t\t\t\ttype=\"nuclear_strike\"\n\t\t\t\t\ttarget={\n\t\t\t\t\t\tprovince=21\n"
              f"\t\t\t\t\t}}\n\t\t\t\t\tunit={{\n\t\t\t\t\t\tair_wing={{ id={wing} type=69 }}\n"
              f"\t\t\t\t\t}}\n\t\t\t\t\traid_source={{\n\t\t\t\t\t\ttype={kind}\n"
              f"\t\t\t\t\t\tprovince={source_province}\n\t\t\t\t\t\ttag=\"GER\"\n\t\t\t\t\t}}\n"
              "\t\t\t\t\tnukes=1\n\t\t\t\t}\n")
    assert HEAD in text
    text = text.replace(HEAD, HEAD + record, 1)
    if date:
        text = text.replace('date="1942.7.1.1"', f'date="{date}"', 1)
    return text


@pytest.fixture(autouse=True)
def _fresh():
    for name in ("_ASSEMBLING_SINCE", "_STUCK_SAID"):
        getattr(projects_raids, name, set()).clear()


def test_1322_plan_raid_names_the_province_under_the_states_air_base(tmp_path, index):  # noqa: F811
    game = Game(tmp_path)
    got = route(game, index)(order("plan_raid", type="nuclear_strike", target_province=21,
                                   air_wing=30))
    assert got.ok, got.text
    assert game.posted[-1][1].args[3] == 12           # the base's province, not the lowest (11)
    assert raid_plan.base_province(index, 1, "air_base") == (12, "")
    assert raid_plan.base_province(index, 1, "rocket_site") == (11, "")


def test_1322_a_state_the_map_gives_no_air_base_is_refused_with_the_reason(tmp_path):
    idx = _index(tmp_path / "game", bases={(2, "air_base"): 21})
    got = route(Game(tmp_path), idx)(order("plan_raid", type="nuclear_strike", target_province=21,
                                           air_wing=30))
    assert not got.ok
    assert "the map places no air base in state 1" in got.text


def test_1322_without_the_map_files_the_plan_is_refused_not_guessed(tmp_path):
    idx = _index(tmp_path / "game", with_map=False)
    got = route(Game(tmp_path), idx)(order("plan_raid", type="nuclear_strike", target_province=21,
                                           air_wing=30))
    assert not got.ok
    assert "could not be read" in got.text


def test_1322_a_raid_with_the_wrong_source_province_is_reported_stuck_with_cancel_and_replan(index):  # noqa: F811
    text = _with_raid(make_save(rows={}), 549, 11)
    stuck = projects_raids.stuck_raids(text, index, "GER")
    assert stuck[549].startswith("for good: its source names province 11")
    assert "stands on province 12" in stuck[549]
    assert "cancel_raid raid=549, then plan_raid again" in stuck[549]
    view = projects_raids.raids(projects_raids.S.SaveScan(text), index, "GER", None)
    row = next(r for r in view["your_raids"] if r.get("id") == 549)
    assert row["stuck"] == stuck[549]


def test_1322_the_stuck_alert_is_said_once(index):  # noqa: F811
    text = _with_raid(make_save(rows={}), 549, 11)
    first = projects_raids.stuck_alerts(text, index, "GER", "1942-07-01")
    assert [a.kind for a in first] == ["raid_stuck"]
    assert "your raid 549 is stuck assembling: for good" in first[0].text
    assert projects_raids.stuck_alerts(text, index, "GER", "1942-07-02") == []


def test_1322_a_raid_whose_wing_already_sits_at_the_source_base_is_flagged(index):  # noqa: F811
    text = _with_raid(make_save(rows={}), 549, 12)      # wing 30 is at base 4, state 1
    stuck = projects_raids.stuck_raids(text, index, "GER")
    assert stuck[549].startswith("its wing 30 already sits at the source air base (state 1)")


def test_1322_a_raid_assembling_longer_than_stuck_days_is_flagged(index):  # noqa: F811
    away = _with_raid(make_save(rows={}), 549, 21, wing=50)    # a wing not at the source base
    assert projects_raids.stuck_raids(away, index, "GER") == {}
    later = _with_raid(make_save(rows={}), 549, 21, wing=50,
                       date=f"1942.7.{2 + raid_plan.STUCK_DAYS}.1")
    stuck = projects_raids.stuck_raids(later, index, "GER")
    assert stuck[549].startswith(f"assembling for {raid_plan.STUCK_DAYS + 1} days")


def test_1322_a_raid_that_moved_on_is_not_flagged(index):  # noqa: F811
    text = make_save()
    assert projects_raids.stuck_raids(text, index, "GER") == {}


@pytest.mark.skipif(not (INSTALL / "map" / "buildings.txt").is_file(), reason="no HOI4 install")
def test_1322_the_real_map_puts_sicilys_air_base_on_1156_where_the_ai_starts_its_raids():
    from hoi4_harness import baked

    idx = baked.offline_channel(str(INSTALL), "USA").index
    # the provinces the game's AI named for these states' air bases in V1-B's saves
    for state, province in {115: 1156, 29: 11548, 110: 6115, 7: 68, 645: 13025,
                            127: 13070, 116: 12003}.items():
        assert raid_plan.base_province(idx, state, "air_base") == (province, ""), state
    found = raid_plan.base_positions(idx)["air_base"]
    assert len(found) == len(idx.states) and all(len(v) == 1 for v in found.values())
