"""#246 item 11: fuel a day between saves (the save's fuel_gain/fuel_cost are placeholders)."""

from types import SimpleNamespace

from hoi4_harness.world import WorldObserver


def pic(day: str, stock: float, top: float = 763500):
    own = SimpleNamespace(economy={"fuel": {"stock": stock, "max": top}})
    world = SimpleNamespace(full=SimpleNamespace(countries={"GER": own}))
    return SimpleNamespace(date=day, world=world)


def test_246_the_fuel_trend_comes_from_the_stock_across_saves():
    observer = WorldObserver("GER", None)
    assert observer.fuel_lines(pic("1939-12-10", 425_720)) == []          # one save: no trend
    line = observer.fuel_lines(pic("1940-05-07", 556_021))[0]
    # 148 game days: the game has no 1940-02-29 (#706)
    assert line == "  Fuel trend (between saves): +880 a day over 148 days"


def test_246_a_falling_stock_says_when_it_runs_out_and_warns_under_a_quarter():
    observer = WorldObserver("GER", None)
    observer.fuel_lines(pic("1941-01-01", 300_000))
    line = observer.fuel_lines(pic("1941-03-02", 150_000))[0]
    assert "-2,500 a day over 60 days, empty in about 60 days at this rate" in line
    assert "the stockpile is under 25% of capacity" in line
