"""#246 item 20: the brief names the victory points that decide each war in contact (public on the
map), and the player's own victory points held by others."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import world as W


class _Layer:
    def __init__(self, states):
        self.states = states

    def state_of(self, province):
        return self.states.get(province)


def test_vp_lines_for_an_enemy_in_contact_and_own_losses(monkeypatch):
    layer = _Layer({100: 1, 101: 2, 102: 3, 200: 9})
    world = W.World(date="1940-05-20", path=None, player="GER")
    owners = {1: "FRA", 2: "FRA", 3: "FRA", 9: "GER"}
    monkeypatch.setattr(W.World, "owner_of", lambda self, p, layer: owners.get(layer.state_of(p)))
    world.controllers = {101: "GER", 200: "FRA"}
    world.vp = {100: 50, 101: 15, 102: 10, 200: 20}
    world.enemies = {"FRA", "ENG"}
    pic = SimpleNamespace(world=world, me="GER", contact={"FRA": [object()]})
    monkeypatch.setattr(W, "vp_names", lambda index: {100: "Paris", 101: "Lyon", 200: "Aachen"})
    lines = W._war_vp_lines(pic, layer, None)
    assert lines[0] == ("  To capitulate FRA, take its victory points: Paris 50 in state 1, "
                        "Lyon 15 in state 2 (held by GER), province 102 10 in state 3; "
                        "it still holds 60 of its 75")
    assert lines[1].startswith("  YOUR victory points held by others: 20 of 20 (Aachen 20 in state")
    assert all("ENG" not in line for line in lines)           # no contact with ENG: no line


def test_no_layer_or_no_vps_no_lines():
    pic = SimpleNamespace(world=W.World(date=None, path=None, player=None), me="GER", contact={})
    assert W._war_vp_lines(pic, None, None) == []
