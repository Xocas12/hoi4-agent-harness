"""#1328: share a facility with the faction, lend a scientist to an ally's, call them home. Every
condition the faction screen asks is checked from the save before a command is posted."""

import pytest

import test_1292_projects_screen as T
from hoi4_harness import cmdchannel, hooks, joint_research, projects_raids
from hoi4_harness import control_profile as CP
from hoi4_harness import savescan as S

LAY = cmdchannel.load_layouts()["commands"]
NAMES = (joint_research.SHARE, joint_research.UNSHARE, joint_research.LEND, joint_research.RECALL)
T.FACTORY.update({int(LAY[n]["factory_rva"], 16): n for n in NAMES})


def _support(ident, leaving=False):
    return (f"\t\t\t\t\t{{\n\t\t\t\t\t\tscientist={{ id={ident} type=73 }}\n"
            "\t\t\t\t\t\tdelayed_unassigned_scientist={ target=10 current=0 "
            f"timed={'yes' if leaving else 'no'} }}\n\t\t\t\t\t}}\n")


def _facility(pid, province, owner, support=(), leaving=(), dismantle=False):
    body = T._program(pid, province, "naval_facility", dismantle=dismantle)
    head, rest = body.split("\n\t\t\t\tprovince", 1)
    lent = ("\t\t\t\tsupportive_scientist={\n" + "".join(_support(i, i in leaving) for i in support)
            + "\t\t\t\t}\n") if support else ""
    return f'{head}\n\t\t\t\tcountry="{owner}"\n\t\t\t\tprovince' + rest.replace(
        "\t\t\t\tdelayed_dismantle", lent + "\t\t\t\tdelayed_dismantle", 1)


def _save(mine=T.LAND, ally=None, shared=(9,), initiative="1.04", members=("GER", "ITA"), pp=100):
    """GER (facility 2 in 3499) and ITA (facility 9 in 6788, shared) in one faction."""
    text = T._save(mine, pp=pp)
    ally = _facility(9, 6788, "ITA") if ally is None else ally
    text = text.replace("\n\t}\n}\ncharacter_manager", "\n\t}\n\tITA={\n\t\tprogram_status={\n" + ally
                        + "\t\t}\n\t}\n}\ncharacter_manager", 1)
    faction = ("faction={\n\tid={ id=1 type=88 }\n\tmembers={\n"
               + "".join(f'\t\t"{m}"\n' for m in members) + "\t}\n\tfaction_programs={\n"
               "\t\tfaction_programs={\n" + "".join(f"\t\t\t{{ id={i} type=83 }}\n" for i in shared)
               + "\t\t}\n\t}\n}\n")
    system = ("faction_system={\n\tcountries={\n1 {\n\t\t\tindex=1\n\t\t\tdata={\n"
              f"\t\t\t\tinitiative={initiative}\n\t\t\t}}\n\t\t}}\n\t}}\n}}\n")
    return text.replace("character_manager={", faction + system + "character_manager={", 1)


def _give(tmp_path, text, name, **args):
    return T._give(tmp_path, text, name, **args)


def test_1328_the_orders_are_offered_at_command_and_static():
    kinds = CP.DOMAINS["projects"].kinds["command"]
    hooks.load()
    for name, commands in joint_research.ORDERS.items():
        assert name in kinds and name not in CP.DOMAINS["projects"].offered(CP.DECIDE)
        with pytest.raises(hooks.OrderError, match="command DLL"):
            hooks.ORDERS[name].fn({}, "GER", None)
        for c in commands:
            assert LAY[c]["status"] == "static" and LAY[c]["needs"] == "class_tests"


def test_1328_share_and_take_back(tmp_path):
    got, game = _give(tmp_path, _save(), "share_facility", facility=3499)
    assert got.ok, got.text
    assert game.posted == [(joint_research.SHARE, {0x28: 83, 0x2c: 2, 0x30: 7})]
    got, game = _give(tmp_path, _save(shared=(2, 9)), "share_facility", facility=3499, stop=True)
    assert got.ok, got.text
    assert game.posted == [(joint_research.UNSHARE, {0x28: 83, 0x2c: 2})]


@pytest.mark.parametrize(("save", "args", "why"), [
    ({"members": ("ITA", "HUN")}, {}, "you are in no faction"),
    ({"initiative": "0.99"}, {}, "costs 1 faction initiative, you have 0.99"),
    ({"shared": (9, 40, 41)}, {}, "shares 3 facilities, the most it can"),
    ({"shared": (2, 9)}, {}, "has this facility already"),
    ({"mine": T._program(2, 3499, "land_facility", dismantle=True)}, {}, "being dismantled (60 days left)"),
    ({}, {"facility": 6788}, "no facility in province 6788"),
    ({}, {"stop": True}, "is not shared with your faction"),
])
def test_1328_share_refused_before_posting(tmp_path, save, args, why):
    got, game = _give(tmp_path, _save(**save), "share_facility", **{"facility": 3499, **args})
    assert not got.ok and why in got.text, got.text
    assert game.asked == []


def test_1328_lend_and_recall(tmp_path):
    got, game = _give(tmp_path, _save(), "lend_scientist", facility=6788, scientist=3)
    assert got.ok and "25 political power" in got.text, got.text
    assert game.posted == [(joint_research.LEND, {0x28: 83, 0x2c: 9, 0x30: 73, 0x34: 3})]
    got, game = _give(tmp_path, _save(ally=_facility(9, 6788, "ITA", (50, 3))), "recall_scientist",
                      scientist=3)
    assert got.ok and "10 days" in got.text, got.text
    assert game.posted == [(joint_research.RECALL, {0x28: 73, 0x2c: 3, 0x30: 83, 0x34: 9})]


@pytest.mark.parametrize(("save", "args", "why"), [
    ({"pp": 24}, {}, "costs 25 political power, you have 24"),
    ({"ally": _facility(9, 6788, "ITA", (50, 51, 52))}, {}, "has 3 supporting scientists"),
    ({"ally": _facility(9, 6788, "ITA", (2,))}, {}, "scientist 2 of yours is there already"),
    ({"ally": _facility(9, 6788, "ITA", dismantle=True)}, {}, "being dismantled"),
    ({"shared": (2, 9)}, {"facility": 3499}, "your own facility"),
    ({"shared": ()}, {}, "shares no facility in province 6788; shared: none"),
    ({"mine": T.LED}, {"scientist": 1}, "works in another facility"),
    ({}, {"scientist": 8}, "not one of your scientists"),
    # lent to one ally's facility already, asked for at another's
    ({"ally": _facility(9, 6788, "ITA", (2,)) + _facility(10, 911, "ITA"), "shared": (9, 10)},
     {"facility": 911, "scientist": 2}, "works in another facility"),
])
def test_1328_lend_refused_before_posting(tmp_path, save, args, why):
    got, game = _give(tmp_path, _save(**save), "lend_scientist",
                      **{"facility": 6788, "scientist": 3, **args})
    assert not got.ok and why in got.text, got.text
    assert game.asked == []


@pytest.mark.parametrize(("support", "leaving", "scientist", "why"), [
    ((3,), (3,), 3, "on the way home already"), ((50,), (), 50, "not one of yours"),
    ((50,), (), 3, "supports no facility")])
def test_1328_recall_refused_before_posting(tmp_path, support, leaving, scientist, why):
    text = _save(ally=_facility(9, 6788, "ITA", support, leaving))
    got, game = _give(tmp_path, text, "recall_scientist", scientist=scientist)
    assert not got.ok and why in got.text and game.asked == [], got.text


def test_1328_the_view_shows_the_shared_facilities_and_what_you_can_do():
    text = _save(ally=_facility(9, 6788, "ITA", (50, 3)))
    out = projects_raids._screen_facts(S.SaveScan(text), None, "GER", T.DEFS, [{"province": "3499"}])
    got = out["faction_research"]
    assert got["your_faction_initiative"] == 1.04 and got["you_can_share"] == {"3499": "yes"}
    row, = got["shared_facilities"]
    assert (row["province"], row["owner"], row["supporting_scientists"]) == ("6788", "ITA", [50, 3])
    assert "scientist 3 of yours is there already" in row["you_can_lend_a_scientist"]
    alone = projects_raids._screen_facts(S.SaveScan(T._save(T.LAND)), None, "GER", T.DEFS, [])
    assert "faction_research" not in alone
