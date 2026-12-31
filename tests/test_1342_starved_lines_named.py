"""#1342: V1-B, GER's air lines asked for factories and got none for months, while the briefing
listed only the five largest lines, so the production_target on them looked like it was working."""

from __future__ import annotations

from hoi4_harness import (
    hooks,
    production,  # noqa: F401 - registers production_target
)
from hoi4_harness import world as W
from hoi4_harness.world import ProductionLine


def _line(equipment, active, requested, kind="military"):
    line = ProductionLine(equipment, requested, 0.9, kind=kind)
    line.requested, line.active, line.short = requested, active, {}
    return line


def _text(lines):
    pic = W.Picture("GER", "1941-05-22", [], {}, {}, {}, {"civ": 100, "mil": 85, "dock": 15}, lines)
    return "\n".join(W._industry_lines(pic, None))


def test_1342_every_line_with_no_factory_is_named_however_many_lines_there_are():
    big = [_line(f"infantry_equipment_{i}", 17, 17) for i in range(5)]
    text = _text(big + [_line("small_plane_airframe_2", 0, 28),
                        _line("ship_hull_light_2", 0, 4, "naval")])
    assert "small_plane_airframe_2 0/28, ship_hull_light_2 0/4" in text
    assert "Lines with no factory or dockyard" in text


def test_1342_nothing_is_said_when_every_line_runs():
    assert "no factory or dockyard" not in _text([_line("infantry_equipment_2", 3, 9)])


def test_1342_the_order_says_a_target_can_get_none():
    assert "gets no factory while the lines above it" in hooks.ORDERS["production_target"].description
