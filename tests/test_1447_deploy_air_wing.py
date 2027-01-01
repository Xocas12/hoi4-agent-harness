"""#1447: deploying planes and missiles from stock onto a base, through CDeployAirWingCommand and
the DLL's opt-in resolve slot. The layout is static (withheld) until a rig run shows the wing."""

from __future__ import annotations

import copy
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import airnavy_cmd as anc
from hoi4_harness import cmdchannel

DEPLOY = "CDeployAirWingCommand"
LAY = cmdchannel.load_layouts()
EXE = Path(os.environ.get("HOI4_EXE", "C:/Program Files (x86)/Steam/steamapps/common/"
                          "Hearts of Iron IV/hoi4.exe"))


def _recipe(**values):
    base = {"country": 5, "base_id": 412, "sub_unit": "nuclear_missile"}
    return cmdchannel.recipe_for(DEPLOY, allow_static=True, class_tests=True, **{**base, **values})


def test_1447_the_deploy_layout_is_confirmed_for_missiles_only():
    lay = LAY["commands"][DEPLOY]
    # EDIT-B3 and EDIT-B4 deployed nuclear missiles live; planes wait for EDIT-B5 (#1469)
    assert lay["status"] == "confirmed" and lay["needs"] == "class_tests"
    assert lay["proven_units"] == ["nuclear_missile"] and "EDIT-B4" in lay["evidence"]
    with pytest.raises(ValueError):
        cmdchannel.recipe_for(DEPLOY, class_tests=False, country=5, base_id=412,
                              sub_unit="nuclear_missile")


def test_1447_the_recipe_writes_the_base_the_symbol_and_the_resolve_slot():
    r = _recipe()
    assert r.flags & cmdchannel.FLAG_RESOLVE and r.flags & cmdchannel.FLAG_OBJECTS
    assert r.wire == 4 and r.ctor_rva == 0x11df0f0 and r.size == 0xa8
    entries, obj, symfind, _s, head, lo, hi = r.args
    assert obj & 0xff == cmdchannel.OBJ_SYMBOL and (obj >> 8) & 0xffff == 0xa4 and symfind == 0x246f60
    assert head == 0x11f1370 | 0x80 << 32 | 0xa4 << 48
    sig = lo.to_bytes(8, "little") + hi.to_bytes(8, "little")
    assert sig.hex() == "40534883ec20488bd94883c128e80ea6"
    fields = {int.from_bytes(r.blob[8 * i:8 * i + 2], "little"):
              int.from_bytes(r.blob[8 * i + 4:8 * i + 8], "little") for i in range(entries)}
    assert fields == {0x28: 5, 0x30: 65, 0x34: 412}
    assert r.blob[8 * entries:].startswith(b"nuclear_missile\0")


def test_1447_no_other_layout_carries_a_resolve():
    assert [n for n, c in LAY["commands"].items() if c.get("resolve_slot")] == [DEPLOY]
    # the same objects layout without it builds no resolve: the flag is opt-in per layout
    plain = copy.deepcopy(LAY)
    del plain["commands"][DEPLOY]["resolve_slot"]
    r = cmdchannel.recipe_for(DEPLOY, layouts=plain, allow_static=True, class_tests=True, country=5,
                              base_id=412, sub_unit="nuclear_missile")
    assert not r.flags & cmdchannel.FLAG_RESOLVE and len(r.args) == 4
    for name, cmd in LAY["commands"].items():
        if name != DEPLOY and cmd.get("mode") == "factory" and cmd.get("objects"):
            assert "resolve_slot" not in cmd, name


def test_1447_a_resolve_goes_only_with_objects_and_slot_8():
    bad = copy.deepcopy(LAY)
    del bad["commands"][DEPLOY]["objects"]
    with pytest.raises(ValueError, match="a resolve goes only with objects"):
        cmdchannel.recipe_for(DEPLOY, layouts=bad, allow_static=True, class_tests=True, country=5,
                              base_id=412)
    bad = copy.deepcopy(LAY)
    bad["commands"][DEPLOY]["resolve_slot"]["slot"] = 9
    with pytest.raises(ValueError, match="only vtable slot 8"):
        cmdchannel.recipe_for(DEPLOY, layouts=bad, allow_static=True, class_tests=True, country=5,
                              base_id=412, sub_unit="nuclear_missile")


def test_1447_the_layout_check_reads_the_resolve_slot_off_the_executable():
    if not EXE.is_file():
        pytest.skip("no hoi4.exe here")
    from hoi4_harness import cmdmap

    data = EXE.read_bytes()
    assert [g for g in cmdmap.check_layouts(data, LAY) if DEPLOY in g] == []
    bad = copy.deepcopy(LAY)
    bad["commands"][DEPLOY]["resolve_slot"].update(sig="40534883ec20488bd94883c128e80ea7")
    assert any("does not start with" in g for g in cmdmap.check_layouts(data, bad))
    bad["commands"][DEPLOY]["resolve_slot"].update(sig=LAY["commands"][DEPLOY]["resolve_slot"]["sig"],
                                              symbol_offset="0xa8")
    assert any("does not read the symbol at 0xa8" in g for g in cmdmap.check_layouts(data, bad))


# --- the order ----------------------------------------------------------------------------------

def _save(stock: int = 2, rocket_planes: int = 0, capacity: int = 100, registered: str = "USA") -> str:
    wings = (f"\t\tair_wing_pool={{\n\t\t\tair_base={{ id=412 type=65 }}\n\t\t\tair_wings={{\n"
             f"\t\t\t\tid={{ id=9 type=69 }}\n\t\t\t\tcount={rocket_planes}\n\t\t\t}}\n\t\t}}\n"
             if rocket_planes else "")
    return ('HOI4txt\ndate="1945.6.19.10"\nequipments={\n\tnuclear_missile_equipment_1={\n'
            "\t\tid={ id=8354 type=70 }\n\t}\n\tfighter_equipment_1={\n\t\tid={ id=10 type=70 }\n\t}\n}\n"
            "countries={\n\tUSA={\n\t\tproduction={\n\t\t\tequipments={\n\t\t\t\tequipment={\n"
            f"\t\t\t\t\tid={{ id=8354 type=70 }}\n\t\t\t\t\tamount={stock}\n\t\t\t\t}}\n\t\t\t}}\n"
            "\t\t}\n\t}\n}\n"
            "strategic_air={\n"
            "\tair_base={\n\t\tid={ id=93 type=65 }\n\t\tstate=1\n\t\tcapacity=200\n"
            '\t\tcountries={\n\t\t\tcountry="USA"\n\t\t}\n\t}\n'
            f"\trocket_site={{\n\t\tid={{ id=412 type=65 }}\n\t\tstate=77\n\t\tcapacity={capacity}\n"
            f'\t\tcountries={{\n\t\t\tcountry="{registered}"\n\t\t}}\n\t}}\n'
            f"\tUSA={{\n{wings}\t}}\n}}\n")


class _Index:
    def equipment_archetype(self, equipment):
        return {"nuclear_missile_equipment_1": "nuclear_missile_equipment",
                "fighter_equipment_1": "fighter_equipment"}.get(equipment)


@pytest.fixture
def index():
    ix = _Index()
    anc._AIR_UNITS[id(ix)] = {
        "nuclear_missile": anc.AirUnit("nuclear_missile", "nuclear_missile",
                                       {"nuclear_missile_equipment": 1}, 1),
        "fighter": anc.AirUnit("fighter", "fighter", {"fighter_equipment": 1}, 100),
        "sam_missile": anc.AirUnit("sam_missile", "sam_missile", {"sam_missile_equipment": 1}, 100)}
    yield ix
    anc._AIR_UNITS.pop(id(ix), None)


def _deploy(index, text, **args):
    w = anc.World(usable_bases={93})
    return anc.plan_wing({"action": "deploy", "unit": "nuclear_missile", "base": 412, **args},
                         w, index, text, "USA")


def test_1447_a_missile_deploys_onto_the_countrys_rocket_site(index):
    plan = _deploy(index, _save())
    assert plan.command == DEPLOY and plan.values == {"base_id": 412, "sub_unit": "nuclear_missile"}
    assert "rocket site 412 (state 77)" in plan.what and "2 days" in plan.what
    assert anc.ACTION_COMMANDS[("wing_order", "deploy")] == DEPLOY


@pytest.mark.parametrize("change,args,why", [
    ({"stock": 0}, {}, "takes 1 nuclear_missile_equipment and you have 0 in stock"),
    ({}, {"unit": "bomber_x"}, "is not an air unit type"),
    ({}, {"unit": "sam_missile"}, "is not deployed by this order yet"),
    ({}, {"base": 7}, "there is no base 7"),
    ({}, {"base": ""}, "deploy needs base"),
    ({}, {"base": 93}, "deploys onto a rocket site; base 93 is an air base"),
    ({"registered": "ENG"}, {}, "not one you may use"),
    ({"rocket_planes": 100}, {}, "base 412 is full: 100 of 100 in use"),
])
def test_1447_a_deploy_the_screen_would_not_offer_is_refused(index, change, args, why):
    with pytest.raises(anc.Refused, match=why):
        _deploy(index, _save(**change), **args)


def test_1447_planes_go_to_an_air_base_not_a_rocket_site(index):
    text = _save().replace("amount=2", "amount=2\n\t\t\t\t}\n\t\t\t\tequipment={\n"
                           "\t\t\t\t\tid={ id=10 type=70 }\n\t\t\t\t\tamount=150")
    with pytest.raises(anc.Refused, match="fighter deploys onto an air base; base 412 is a rocket site"):
        _deploy(index, text, unit="fighter")
    assert _deploy(index, text, unit="fighter", base=93).values == {"base_id": 93, "sub_unit": "fighter"}


class _Chan:
    def __init__(self):
        self.recipes = []

    def class_tests_on(self):
        return True

    def post_wait(self, recipe, s):
        self.recipes.append(recipe)
        return SimpleNamespace(posted=True, refused=None)


@pytest.mark.parametrize("unproven,posted", [((), ["nuclear_missile"]),
                                              (("air",), ["nuclear_missile", "fighter"])])
def test_1447_planes_are_not_deployed_until_proven_live(unproven, posted):
    # #1469: one layout serves missiles (proven in EDIT-B3/B4) and planes (EDIT-B5); its
    # proven_units keeps planes back unless the game opted air in as unproven
    from hoi4_harness import deskcmd
    ch = _Chan()
    r = deskcmd.AirNavyRoute("USA", lambda o, rule=None: None, lambda: ch, Path("x"),
                             lambda: {"USA": 5}, None, unproven=unproven)
    for unit, base in (("nuclear_missile", 412), ("fighter", 93)):
        plan = SimpleNamespace(command=DEPLOY, values={"base_id": base, "sub_unit": unit})
        if unit in posted:
            r._send(ch, plan)                     # noqa: SLF001
        else:
            with pytest.raises(deskcmd.NotNow, match="deploying fighter is not proven live yet"):
                r._send(ch, plan)                 # noqa: SLF001
    assert [rc.blob[8 * rc.args[0]:].split(b"\0")[0].decode() for rc in ch.recipes] == posted
