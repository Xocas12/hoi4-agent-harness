"""#1251: until the raids screen's reach formula is in, every plan_raid answer and the raids view
say that reach was not checked, with the source and target planned for."""

from __future__ import annotations

from hoi4_harness import projects_raids
from hoi4_harness import savescan as S
from test_1023_raid_orders import Game, index, order, route  # noqa: F401 - index is a fixture


def test_1251_a_posted_plan_says_reach_was_not_checked_with_its_source_and_target(tmp_path, index):  # noqa: F811
    got = route(Game(tmp_path), index)(order("plan_raid", type="nuclear_strike",
                                             target_province=21, air_wing=30))
    assert got.ok, got.text
    assert projects_raids.REACH_NOTE in got.text
    assert "(source air_base at province 11, target province 21)" in got.text


def test_1251_a_refused_plan_says_it_too_and_a_launch_does_not(tmp_path, index):  # noqa: F811
    got = route(Game(tmp_path), index)(order("plan_raid", type="no_such_type", target_province=21))
    assert not got.ok and "refused" in got.text and projects_raids.REACH_NOTE in got.text
    got = route(Game(tmp_path), index)(order("launch_raid", raid=999))
    assert projects_raids.REACH_NOTE not in got.text


def test_1251_the_raids_view_says_reach_is_not_checked(monkeypatch):
    monkeypatch.setattr(projects_raids, "REACH", {})        # no DLL read for GER (#1256)
    view = projects_raids.raids(S.SaveScan('date="1941.7.20.12"\n'), None, "GER", None)
    assert view["reach"] == projects_raids.REACH_NOTE
    assert "reach is not checked by the harness" in view["reach"]
    assert "cancelled at the next daily update" in view["reach"]
    assert "not yet seen in a game" in view["reach"]
    assert "command power comes back is unverified" in view["reach"]
    for name in projects_raids.UNLIMITED_AI_RANGE:
        assert name in view["reach"]


def test_1251_a_raid_types_detail_says_it_too(index, monkeypatch):  # noqa: F811
    monkeypatch.setattr(projects_raids, "REACH", {})        # no DLL read for GER (#1256)
    view = projects_raids.raids(S.SaveScan('date="1941.7.20.12"\n'), index, "GER", "nuclear_strike")
    assert "error" not in view, view
    assert view["reach"] == projects_raids.REACH_NOTE
