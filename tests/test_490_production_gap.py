"""#490: running/requested lines with no explanation read as idle factories short of steel and
rubber (fact-check, 1943). Every military factory was on a line; the save's own shortages were
chromium and tungsten."""

from hoi4_harness import world as W
from hoi4_harness.types import ProductionLine


def _line(equipment, active, requested, short=None, kind="military"):
    line = ProductionLine(equipment, requested, 0.9, kind=kind)
    line.requested, line.active, line.short = requested, active, short or {}
    return line


def _pic(lines, mil=154, source="production screen, log 1943-07-01"):
    pic = W.Picture("GER", "1943-07-01", [], {}, {}, {}, {"civ": 161, "mil": mil, "dock": 26}, lines)
    pic.industry_source = source
    return pic


LINES = [_line("infantry_equipment_2", 47, 50), _line("small_plane_airframe_2", 2, 28),
         _line("medium_tank_chassis_3", 105, 147, {"tungsten": 18.11976, "chromium": 28.0}),
         _line("ship_hull_carrier_1", 1, 1, {"chromium": 1.0}, kind="naval")]


def test_490_every_factory_assigned_says_so_and_that_none_is_idle():
    text = "\n".join(W._industry_lines(_pic(LINES), None))
    assert "all 154 military factories are assigned; the lines ask for 225, 71 more than you have" in text
    assert "(no factory is idle)" in text


def test_490_names_only_the_shortages_the_save_shows():
    text = "\n".join(W._industry_lines(_pic(LINES), None))
    assert "medium_tank_chassis_3 (chromium 28, tungsten 18)" in text
    assert "ship_hull_carrier_1 (chromium 1)" in text
    assert "steel" not in text and "rubber" not in text


def test_490_no_shortage_says_no_line_is_short():
    lines = [_line("infantry_equipment_2", 47, 50), _line("small_plane_airframe_2", 2, 28)]
    text = "\n".join(W._industry_lines(_pic(lines, mil=49), None))
    assert "no line is short of a resource (save)" in text


def test_490_factories_on_no_line_are_counted_not_called_idle():
    lines = [_line("infantry_equipment_2", 40, 50)]
    text = "\n".join(W._industry_lines(_pic(lines, mil=60), None))
    assert "40 of your 60 military factories run on lines in the save; the lines ask for 50" in text
    assert "no factory is idle" not in text
