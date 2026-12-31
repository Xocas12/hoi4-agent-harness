"""#1348: a line the lines above starve could only be heard about, not fixed: no order set a
line's factories, moved it or closed it."""

from __future__ import annotations

import pytest

from hoi4_harness import industry_save, linecmd, live_routes
from hoi4_harness import world as W
from hoi4_harness.control_profile import parse
from hoi4_harness.deskcmd import Refused


def _line(ident, design, asked, held, priority, key="military_lines"):
    return (key, [("id", [("id", str(ident)), ("type", "56")]),
                  ("equipment_variant_index", [("id", design), ("type", "70")]),
                  ("requested_factories", str(asked)), ("active_factories", str(held)),
                  ("priority", str(priority))])


def _industry(date="1941.5.22", fighter=(28, 0, 2), rows=None):
    got = industry_save.Industry("GER")
    got.date = date
    got.designs = {"1": ("infantry_equipment_2", "", "GER"), "2": ("small_plane_airframe_2", "", "GER"),
                   "3": ("ship_hull_heavy_2", "", "GER")}
    got.states = {"1": [("owner", "GER"), ("buildings", [("arms_factory", [("level", "20")]),
                                                        ("dockyard", [("level", "8")])])]}
    asked, held, priority = fighter
    got.production = rows or [_line(10, "1", 17, 17, 0), _line(11, "1", 3, 3, 1),
                              _line(12, "2", asked, held, priority),
                              _line(13, "3", 2, 2, 3, "naval_lines")]
    return got


def _plan(name, **args):
    return linecmd.plan(name, args, _industry(), "GER", None)


def test_1348_a_line_is_read_with_its_place_and_factories_held_and_asked():
    rows = {r.id: r for r in linecmd.lines(_industry())}
    assert (rows[12].place, rows[12].held, rows[12].asked, rows[12].equipment) == \
        (3, 0, 28, "small_plane_airframe_2")
    assert (rows[13].kind, rows[13].place) == ("naval", 1)


def test_1348_setting_factories_posts_the_difference_and_says_what_the_line_can_hold():
    values, words, keep = _plan("set_line_factories", line="12", factories=10)
    assert values == {"line_type": 56, "line_id": 12, "delta": -18}
    assert "the lines above ask for 20 of your 20, so it can hold only 0" in words
    assert "efficiency" in words and keep["factories"] == 10


@pytest.mark.parametrize(("args", "why"), [
    ({"line": "12", "factories": 21}, "you have 20 military factories"),
    ({"line": "13", "factories": 6}, "at most 5 dockyards"),
    ({"line": "12", "factories": 28}, "asks for 28 already"),
    ({"line": "99", "factories": 1}, "there is no such line"),
    ({"line": "infantry_equipment_2", "factories": 1}, "name one by id"),
])
def test_1348_a_refused_count_names_the_condition(args, why):
    with pytest.raises(Refused, match=why):
        _plan("set_line_factories", **args)


def test_1348_moving_a_line_takes_the_priority_of_the_line_at_that_place():
    values, words, _keep = _plan("move_line", line="small_plane_airframe_2", place=1)
    assert values == {"line_type": 56, "line_id": 12, "priority": 0}
    assert "low efficiency" in words
    for place, why in ((4, "1 \\(the top\\) to 3"), (3, "at place 3 already")):
        with pytest.raises(Refused, match=why):
            _plan("move_line", line="12", place=place)


def test_1348_closing_a_line_names_what_is_lost():
    values, words, keep = _plan("close_line", line="12")
    assert values == {"line_type": 56, "line_id": 12} and keep["closed"]
    assert "lost" in words


def test_1348_a_later_save_that_differs_is_reported_and_the_order_s_own_save_is_not():
    book = {"12": {"factories": 10, "place": 1, "equipment": "small_plane_airframe_2",
                   "date": "1941.5.22"}}
    assert linecmd.changed_back(book, _industry()) == []
    later = linecmd.changed_back(book, _industry("1941.6.3", fighter=(4, 0, 2)))
    assert later == ["small_plane_airframe_2 (line 12): you set 10 factories, it now asks for 4",
                     "small_plane_airframe_2 (line 12): you put it at place 1, it is at 3"]
    shut = {"12": {"closed": True, "equipment": "small_plane_airframe_2", "date": "1941.5.22"}}
    assert "open again" in linecmd.changed_back(shut, _industry("1941.6.3"))[0]


def test_1348_offered_only_with_unproven_production_until_seen_live(tmp_path):
    def route(unproven):
        return linecmd.LineRoute("GER", lambda: None, tmp_path / "a", lambda: {}, unproven=unproven)

    assert not route(False).usable() and route(True).usable()
    assert "production-unproven" in parse("commander,unproven=production").route_words()
    assert "production-unproven" not in parse("commander").route_words()
    for kind in linecmd.ORDERS:
        assert kind in live_routes.HIDDEN


def test_1348_the_starved_lines_text_names_the_orders_when_they_are_offered(monkeypatch):
    line = W.ProductionLine("small_plane_airframe_2", 28, 0.0, kind="military")
    line.requested, line.active, line.short = 28, 0, {}
    pic = W.Picture("GER", "1941-05-22", [], {}, {}, {}, {"civ": 1, "mil": 20, "dock": 1}, [line])
    assert "move_line" not in "\n".join(W._industry_lines(pic, None))
    monkeypatch.setitem(linecmd.ROUTES, "GER", object())
    assert "move_line it up" in "\n".join(W._industry_lines(pic, None))


def test_1348_the_no_effect_text_names_the_orders_when_they_are_offered(monkeypatch):
    from types import SimpleNamespace

    from hoi4_harness import production, savescan

    monkeypatch.setattr(industry_save, "from_context", lambda ctx: _industry())
    monkeypatch.setattr(savescan, "of", lambda ctx: SimpleNamespace(
        country=lambda tag, key: {"llmb_pt_fighter": "20.000"}))
    monkeypatch.setattr(production, "target_id", lambda ident, index: ("fighter", "role")
                        if ident in ("fighter", "small_plane_airframe_2") else (ident, "family"))
    ctx = SimpleNamespace(tag="GER", index=None)
    assert "No order of yours moves a line" in production.dead_targets(ctx)[0]
    monkeypatch.setitem(linecmd.ROUTES, "GER", SimpleNamespace(book={}))
    assert "move_line the line up" in production.dead_targets(ctx)[0]
