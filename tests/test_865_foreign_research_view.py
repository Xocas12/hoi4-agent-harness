"""#865: a foreign country's research as its intel shows it (names only) is listed, not a crash."""

from types import SimpleNamespace

from hoi4_harness import world


def _pic():
    return SimpleNamespace(me="GER", date="1939.8.15.1")


def test_865_foreign_research_names_are_listed_without_an_exception():
    data = {"tag": "POL", "researching": ["infantry_weapons1", "gw_artillery"]}
    out = world._research(data, _pic(), None)
    assert out["researching"] == ["infantry_weapons1", "gw_artillery"]
    assert "research_note" not in out           # no days were estimated for names


def test_865_own_rows_keep_their_done_share_and_days_left(monkeypatch):
    monkeypatch.setattr(world, "_tech_costs",
                        lambda index: {"infantry_weapons1": {"research_cost": 1.0,
                                                             "start_year": 1936}})
    data = {"tag": "GER", "researching": [{"technology": "infantry_weapons1", "points": 10}]}
    out = world._research(data, _pic(), object())
    row = out["researching"][0]
    assert row["technology"] == "infantry_weapons1"
    assert row["done"].endswith("%") and "days_left_at_base_speed" in row
    assert "research_note" in out
