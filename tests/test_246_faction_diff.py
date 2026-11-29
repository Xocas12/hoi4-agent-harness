"""#246 item 30: faction joins and departures between two saves, since on_join_faction does not
fire on add_to_faction."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness.world import faction_changes, faction_members


def _world(factions):
    return SimpleNamespace(full=SimpleNamespace(factions=factions))


def test_members_by_faction():
    world = _world([{"template": "axis", "members": ["GER", "ITA"]}, {"template": "", "members": ["SOV"]}])
    assert faction_members(world) == {"axis": {"GER", "ITA"}, "SOV": {"SOV"}}
    assert faction_members(SimpleNamespace(full=None)) is None


def test_changes_name_joins_leaves_new_and_gone():
    before = {"axis": {"GER", "ITA"}, "allies": {"ENG", "FRA"}, "comintern": {"SOV"}}
    after = {"axis": {"GER", "ITA", "HUN"}, "allies": {"ENG"}, "copro": {"JAP", "MAN"}}
    assert faction_changes(before, after) == [
        "FRA left allies", "HUN joined axis", "faction comintern dissolved", "new faction copro (JAP, MAN)"]
    assert faction_changes(before, before) == []
    assert faction_changes(before, None) == []
