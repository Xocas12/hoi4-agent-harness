"""#733: divisions a move ordered are taken back by the game's AI within days (rig probe
2026-12-26: all 9 by day 3.5, a new army too), and the controller never looked again. The hold:
for 30 game days after the intent, every 48 game hours at most, a division a newer save shows
astray (not in the destination state, not marching there) is ordered back, at most 4 times, inside
the caps. Also: divisions are named from a save at most 72 game hours behind the game. Fakes only:
the layer, transport and desk of test_530."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import responder
from hoi4_harness.micro import own_units, tactical
from hoi4_harness.watch import game_hour
from test_530_front_intent import Transport, decode, div, make_desk, rows
from test_639_micro_lands import save_text


class Picture:
    """A division source with the fields own_units.Source has: the save's date, battles and
    where each division is marching."""

    def __init__(self, divisions, date, headings=None, battles=()):
        self.divisions, self.date = list(divisions), date
        self.headings, self.battles = dict(headings or {}), frozenset(battles)

    def __call__(self):
        return list(self.divisions)


def hour_of(date):
    return game_hour(date)


def desk_with(tmp_path, picture, transport):
    desk, _, clock = make_desk(tmp_path, None, transport=transport)
    desk.controller.divisions = picture
    return desk, clock


def given(tmp_path, n=3):
    """A finished move of n divisions from state 1 to state 2 (touching: marches) at 1942.7.19.0."""
    t = Transport()
    start = "1942.7.19.0"
    pic = Picture([div(k, 10, org=60 + k) for k in range(1, n + 1)], start)
    desk, clock = desk_with(tmp_path, pic, t)
    clock["hour"] = hour_of(start)
    desk.call({"action": "move", "state": 1, "to_state": 2, "divisions": n})
    desk.tick()
    assert desk.book.at(1).status == "done" and len(t.sent) == n
    return desk, clock, pic, t


def test_733_a_division_taken_back_is_ordered_to_the_destination_again_after_48_hours(tmp_path):
    desk, clock, pic, t = given(tmp_path)
    # two days on: 1 arrived, 2 back at the source (the AI took them)
    pic.divisions = [div(1, 20), div(2, 10), div(3, 11)]
    pic.date = "1942.7.21.0"
    clock["hour"] = hour_of("1942.7.20.23")              # 47 hours: not yet
    desk.tick()
    assert len(t.sent) == 3 and not rows(tmp_path, "re-ordered")
    clock["hour"] = hour_of("1942.7.21.1")
    desk.tick()
    back = rows(tmp_path, "re-ordered")
    assert sorted(r["division"] for r in back) == ["2:51", "3:51"]
    assert all(r["command"] == "CMoveCommand" and r["was_state"] == 1 and r["arrived"] == 1 for r in back)
    assert sorted(decode(m)["unit_id"] for m in t.sent[3:]) == [2, 3]
    assert desk.book.at(1).held == {"2:51": 1, "3:51": 1}
    # the same hour again, or a save no newer than the last look: nothing more
    desk.tick()
    clock["hour"] += 60
    desk.tick()
    assert len(t.sent) == 5
    assert "2 order(s) back to state 2" in desk.listing()


def test_733_marching_gone_and_arrived_divisions_are_left_alone_and_a_held_row_says_so(tmp_path):
    desk, clock, pic, t = given(tmp_path)
    # 1 arrived, 2 marching to province 21 (state 2), 3 gone
    pic.divisions, pic.headings, pic.date = [div(1, 20), div(2, 11)], {"2:51": 21}, "1942.7.21.6"
    clock["hour"] = hour_of("1942.7.21.6")
    desk.tick()
    assert len(t.sent) == 3 and not rows(tmp_path, "re-ordered")
    (held,) = rows(tmp_path, "held")
    assert held["arrived"] == 1 and held["ordered"] == 3
    # marching somewhere else is astray
    pic.headings, pic.date = {"2:51": 12}, "1942.7.23.8"
    clock["hour"] = hour_of("1942.7.23.8")
    desk.tick()
    assert [r["division"] for r in rows(tmp_path, "re-ordered")] == ["2:51"]


def test_733_at_most_four_times_per_division_and_only_for_30_days(tmp_path):
    desk, clock, pic, t = given(tmp_path, n=1)
    pic.divisions = [div(1, 10)]
    for k in range(6):
        pic.date = f"1942.7.{21 + 2 * k}.12"
        clock["hour"] = hour_of(pic.date)
        desk.tick()
    assert len(rows(tmp_path, "re-ordered")) == tactical.MAX_REORDERS == 4
    # a fresh intent, and a look 31 days on: past the hold
    desk2, clock2, pic2, t2 = given(tmp_path / "b", n=1)
    pic2.divisions, pic2.date = [div(1, 10)], "1942.8.20.0"
    clock2["hour"] = hour_of("1942.8.20.0")
    assert desk2.holding(clock2["hour"]) == []
    desk2.tick()
    assert len(t2.sent) == 1 and not rows(tmp_path / "b", "re-ordered")


def test_733_the_hold_uses_the_quiet_province_for_a_redeployment(tmp_path):
    t = Transport()
    start = "1942.7.19.0"
    pic = Picture([div(1, 10, org=90), div(9, 30), div(8, 32)], start)
    desk, clock = desk_with(tmp_path, pic, t)
    clock["hour"] = hour_of(start)
    desk.call({"action": "move", "state": 1, "to_state": 3, "divisions": 1})   # not touching
    desk.tick()
    pic.divisions, pic.date, pic.battles = [div(1, 11), div(9, 30), div(8, 32)], "1942.7.22.0", {30}
    clock["hour"] = hour_of("1942.7.22.0")
    desk.tick()
    (back,) = rows(tmp_path, "re-ordered")
    assert back["command"] == "CStrategicRedeploymentCommand" and back["province"] == 32


def test_733_divisions_are_named_from_a_save_at_most_72_game_hours_old(tmp_path):
    assert own_units.FRESH_HOURS == 72
    saves = tmp_path / "save games"
    saves.mkdir()
    import os
    import time

    path = saves / "a.hoi4"
    path.write_bytes(save_text("1942.7.16.0", {"GER": [(1, 51, 10, 50.0)]}).encode())
    old = time.time() - 30
    os.utime(path, (old, old))
    asked = []
    src = own_units.Source(saves, "GER", now=lambda: hour_of("1942.7.19.12"), ask=lambda: asked.append(1),
                           bound_s=5.0)
    assert src() is None and asked == [1]                   # 84 hours behind: not fresh
    src2 = own_units.Source(saves, "GER", now=lambda: hour_of("1942.7.18.23"), bound_s=5.0)
    assert [d.key for d in src2()] == ["1:51"]              # 71 hours behind: fresh


def test_733_the_units_read_takes_where_a_division_is_marching():
    text = save_text("1942.7.19.0", {"GER": [(1, 51, 10, 50.0), (2, 51, 11, 40.0)]})
    text = text.replace("\t\t\t\tlocation=10\n", "\t\t\t\tpath={\n\t\t\t\t\t11 12 21 \n\t\t\t\t}\n"
                        "\t\t\t\tlocation=10\n", 1)
    units = own_units.units_of(text.encode(), "GER")
    assert [(u.key, u.heading) for u in units] == [("1:51", 21), ("2:51", None)]


def test_733_the_responder_runs_the_desk_while_an_intent_is_in_its_hold(tmp_path):
    desk, clock, pic, t = given(tmp_path)
    assert not desk.owed() and desk.holding(clock["hour"])
    pic.divisions, pic.date = [div(1, 10), div(2, 10), div(3, 10)], "1942.7.21.6"
    clock["hour"] = hour_of("1942.7.21.6")
    logs = []
    fake = SimpleNamespace(fronts=desk, tag="GER", _log=logs.append)
    thread = responder.Responder.fronts_tick(fake)
    assert thread is not None
    thread.join(5)
    assert len(rows(tmp_path, "re-ordered")) == 3
    assert any("ordered back to their destination (hold)" in line for line in logs)
