"""#246 item 24: the player's own land battles flag stacking, over-width (from its own templates'
widths and the terrain's) and forts; forts are read from the save's province buildings; a push
order on a state with level-5 forts is warned about."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import battles as B
from hoi4_harness.env import HOI4Env
from hoi4_harness.world import read_provinces

PROVINCES = ("provinces={\n\t310={\n\t\tvictory_points=3\n\t\tbuildings={\n\t\t\tbunker={\n"
             "\t\t\t\tlevel=6\n\t\t\t}\n\t\t\tcoastal_bunker={\n\t\t\t\tlevel=2\n\t\t\t}\n\t\t}\n\t}\n"
             "\t311={\n\t\tvictory_points=1\n\t}\n}\n")


def test_forts_are_read_land_only():
    forts: dict[int, int] = {}
    read_provinces(PROVINCES, forts)
    assert forts == {310: 6}


def _battle(front=4, width=None, terrain="plains", fort=0, side="attacker"):
    own = B.Side(countries=["GER"], divisions=front, front=front, width=width)
    other = B.Side(countries=["FRA"], divisions=3, front=3)
    att, dfn = (own, other) if side == "attacker" else (other, own)
    return B.Battle("land", "1", 310, None, terrain, 30, att, dfn, side, fort=fort)


def test_quiet_when_nothing_is_wrong():
    assert B._flags(_battle(front=4, width=60)) == []


def test_stacking_over_width_and_forts():
    flags = B._flags(_battle(front=7, width=120, fort=6))
    assert flags[0].startswith("STACKING: 7 of your divisions on the line, past 5")
    assert flags[1].startswith("OVER-WIDTH: your line is 120 wide on plains (70, +35")
    assert flags[2].startswith("FORT level 6")


def test_mild_width_and_no_fort_note_when_defending():
    flags = B._flags(_battle(front=4, width=80, fort=6, side="defender"))
    assert flags == ["width 80 on plains (70): over-width unless attacked from two or more directions"]


def test_width_is_summed_from_own_templates():
    div = SimpleNamespace(template="Inf", key="k1", organisation=50.0, strength=1.0)
    raw_side = B.RawSide(keys=["k1", "k2"], front=["k1", "k2"], tags=["GER"])
    raw = B.RawBattle("land", "1", 310, 30, "plains", raw_side, B.RawSide(tags=["FRA"]))
    by_key = {"k1": div, "k2": SimpleNamespace(template="Inf", key="k2", organisation=50.0, strength=1.0)}
    side = B._side(raw, "attacker", raw_side, raw.defender, by_key, {"k1", "k2"}, {}, {},
                   detail=False, own=True, widths={"Inf": 20})
    assert side.width == 40


def test_a_push_into_big_forts_is_warned():
    layer = SimpleNamespace(states={7: SimpleNamespace(provinces=[310, 311])})
    env = SimpleNamespace(world=SimpleNamespace(world=SimpleNamespace(forts={310: 6}), layer=layer))
    env._state_id = lambda ident: int(ident)
    assert "forts up to level 6" in HOI4Env._fort_note(env, "7")
    env.world.world.forts = {310: 3}
    assert HOI4Env._fort_note(env, "7") == ""
