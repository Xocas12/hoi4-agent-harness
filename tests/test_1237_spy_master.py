"""#1237: becoming spy master is refused where the game would refuse it, and is done only when a
later save names the country in the first of its faction's intelligence seats."""

from __future__ import annotations

import pytest

import test_1075_intelligence_orders as base
from hoi4_harness import cmdchannel, spy_plan
from test_1073_spy_live_check import live  # noqa: F401
from test_1075_intelligence_orders import Game, index, order, remember, route  # noqa: F401

THREE = {"upgrade_economy_civilian": 1, "upgrade_passive_defense": 1, "upgrade_portable_radios": 1}
plain = base.make_save


def save_with(a: dict) -> str:
    owner = f'\t\t\t\towner="{a["seat"]}"\n' if a.get("seat") else ""
    seats = ("\tupgrades={\n\t\tslots={\n\t\t\t{\n" + owner + "\t\t\t\tmodifier={\n"
             '\t\t\t\t\tname="HSpymaster!"\n\t\t\t\t}\n\t\t\t}\n'
             '\t\t\t{\n\t\t\t\towner="ITA"\n\t\t\t}\n\t\t}\n\t}\n')
    system = ("faction_system={\n\tcountries={\n\t\t{\n\t\t\tindex=1\n\t\t\tdata={\n"
              f"\t\t\t\tinitiative={a.get('initiative', 2)}\n\t\t\t}}\n\t\t}}\n\t}}\n}}\n")
    text = plain(a).replace('\tname="Axis"\n}\n', '\tname="Axis"\n' + seats + "}\n" + system)
    assert "faction_system" in text
    return text


class Seats(Game):
    """The fake game with the faction's seats: the command takes the empty one and is paid for."""

    def do(self, name, v):
        if name == "CBecomeSpyMasterCommand":
            self.agency["seat"], self.agency["initiative"] = "GER", self.agency.get("initiative", 2) - 1
        else:
            super().do(name, v)


@pytest.fixture(autouse=True)
def seats(monkeypatch):
    monkeypatch.setattr(base, "make_save", save_with)


def take(tmp_path, index, deaf=False, **kw):  # noqa: F811
    game = Seats(tmp_path, **{"upgrades": THREE, **kw})
    game.deaf = deaf
    return route(game, index)(order("run_agency", action="become_spy_master")), game


def test_1237_the_empty_seat_is_taken_and_the_save_says_so(tmp_path, index):  # noqa: F811
    got, game = take(tmp_path, index)
    assert got.ok and "spy master is GER" in got.text
    assert [name for name, _v in game.posted] == ["CBecomeSpyMasterCommand"]


def test_1237_an_order_the_game_let_fall_is_not_done(tmp_path, index):  # noqa: F811
    got, game = take(tmp_path, index, deaf=True)
    assert game.posted and not got.ok and "spy master is nobody" in got.text
    assert got.pending and "sent, not confirmed" in got.text


def test_1237_a_command_whose_save_cannot_be_read_is_sent_not_confirmed(tmp_path, index):  # noqa: F811
    game = Seats(tmp_path, upgrades=THREE)
    r = route(game, index)
    read = r._world

    def world(channel, fresh=False):
        if fresh:
            raise OSError("in use")
        return read(channel, fresh=fresh)
    r._world = world
    got = r(order("run_agency", action="become_spy_master"))
    assert game.posted and got.pending and not got.ok
    assert "sent, not confirmed" in got.text and "could not be read" in got.text


def test_1237_a_refused_order_was_not_sent(tmp_path, index):  # noqa: F811
    got, _game = take(tmp_path, index, seat="ITA")
    assert not got.pending and "sent" not in got.text


@pytest.mark.parametrize("kw,why", [
    (dict(seat="ITA"), "ITA is your faction's spy master"),
    (dict(seat="GER"), "spy master already"),
    (dict(upgrades={"upgrade_passive_defense": 4}), "3 different agency upgrades and you have 1"),
    (dict(initiative=0.92), "costs 1 faction initiative and you have 0.92")])
def test_1237_the_order_is_refused_where_the_game_would(tmp_path, index, kw, why):  # noqa: F811
    got, game = take(tmp_path, index, **kw)
    assert not got.ok and why in got.text and not game.posted


def test_1237_the_seat_and_the_initiative_are_read_from_the_save():
    w = spy_plan.world(save_with(base.agency(seat="ITA", initiative=1.5)), "GER")
    assert (w.spy_master, w.initiative) == ("ITA", 1.5)
    assert spy_plan.world(plain(base.agency()), "GER").spy_master == ""


@pytest.mark.parametrize("deaf", [False, True])
def test_1237_the_rig_step_counts_only_a_seat_taken_and_paid_for(live, tmp_path, index, deaf):  # noqa: F811
    game = Seats(tmp_path, upgrades=THREE)
    game.deaf = deaf
    s = live.Session({"GER": route(game, index)}, lambda: save_with(game.agency),
                     lambda tag, seconds: cmdchannel.Ack(1, posted=True, held=8, skipped=1),
                     tmp_path / "out", sleep=lambda x: None, say=lambda line: None)
    s.tags = {"GER"}
    s.save()
    assert s.step("spy_master", "GER", live.take_seat(s, "GER")) is not deaf
    assert ("initiative 2 -> 1" in s.report["steps"]["spy_master"]["says"]) is not deaf
