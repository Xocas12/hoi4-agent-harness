"""#1023: the LLM plans, launches and cancels raids and nuclear strikes itself, through the raids
screen's own commands (#1022). The raids view lists what the screen would let the country run
now; ``plan_raid``, ``launch_raid`` and ``cancel_raid`` are offered at ``raids=command`` only and
posted only while the layouts are allowed (``raids-unproven`` until a rig run confirms them); the
route refuses what the screen would refuse, from a save asked for now, and returns the phase the
next save shows. The game is a fake that takes each recipe as the DLL would and writes the save;
the synthetic save and game files are laid out as the 1.20 rig autosave and install lay them out.
The last test reads a real 1942 rig save when this PC has one."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import cmdchannel, deskcmd, hooks, live_routes, projects_raids, raid_plan, tools
from hoi4_harness import control_profile as CP
from hoi4_harness.baked import Delivered, Delivery
from hoi4_harness.identifiers import IdentifierIndex, Playset

LAY = cmdchannel.load_layouts()
SAVE_FACTORY = int(LAY["commands"]["CAutosave"]["factory_rva"], 16)
CREATE, LAUNCH, CANCEL = "CCreateRaidCommand", "CExecuteRaidCommand", "CCancelRaidCommand"
ORDERS = ("plan_raid", "launch_raid", "cancel_raid")
CTORS = {int(LAY["commands"][n]["ctor_rva"], 16): n for n in (CREATE, LAUNCH, CANCEL)}
INDEXES = {"GER": 1, "ENG": 2, "ITA": 3, "SWE": 4}

# --- the game files ---------------------------------------------------------------------------

STATES = {1: ("GER", (11, 12)), 2: ("ENG", (21, 22)), 3: ("ENG", (31,)), 4: ("ITA", (41,)),
          5: ("SWE", (51,))}

RAIDS = """types = {
\tnuclear_strike = {
\t\tdays_to_prepare = 30
\t\tcategory = nuclear_raids
\t\tcommand_power = 20 # command power allocation cost
\t\tlaunchable = { has_war_with = FROM }
\t\ttarget_type = { province = any }
\t\tunit_requirements = { equipment = { type = { strategic_bomber } amount = { min = 10 } } }
\t\tunit_requirements = { equipment = { type = { strat_bomber_intercontinental_equipment }
\t\t\tamount = { min = 10 } } }
\t\tessential_equipment = { nukes = 1 }
\t\tstarting_point = { types = { air_base } }
\t}
\tthermonuclear_strike = {
\t\tcategory = nuclear_raids
\t\tcommand_power = 20
\t\tlaunchable = { has_war_with = FROM }
\t\ttarget_type = { province = any }
\t\tunit_requirements = { equipment = { type = { strategic_bomber } amount = { min = 10 } } }
\t\tnuke_type = thermonuclear_bomb
\t\tessential_equipment = { nukes = 1 }
\t\tstarting_point = { types = { air_base } }
\t}
\tnuclear_missile_strike = {
\t\tcategory = nuclear_raids
\t\tcommand_power = 5
\t\tlaunchable = { has_war_with = FROM }
\t\ttarget_type = { province = any }
\t\tunit_requirements = { equipment = { type = { nuclear_missile_equipment } amount = { min = 1 } } }
\t\tessential_equipment = { nukes = 1 }
\t\tstarting_point = { types = { rocket_site } }
\t}
\tfacility_strike = {
\t\tdays_to_prepare = 90
\t\tcategory = air_raids
\t\tcommand_power = 25
\t\tlaunchable = { has_war_with = FROM }
\t\ttarget_type = { building = { tags = facility } }
\t\tunit_requirements = { equipment = { type = { tactical_bomber } amount = { min = 70 } } }
\t\tunit_requirements = { equipment = { type = { strategic_bomber } amount = { min = 70 } } }
\t\tstarting_point = { types = { air_base } }
\t}
\tmine_sabotage_raid = {
\t\tcategory = paratrooper_raids
\t\tcommand_power = 15
\t\ttarget_type = { state = { } }
\t\tunit_requirements = { battalion_types = { paratrooper = { min = 3 } } }
\t\tstarting_point = { types = { air_base } }
\t}
\tgrand_raid = {
\t\tcategory = air_raids
\t\tcommand_power = 500
\t\ttarget_type = { province = any }
\t\tunit_requirements = { equipment = { type = { strategic_bomber } amount = { min = 1 } } }
\t\tstarting_point = { types = { air_base } }
\t}
}
"""

FILES = {
    "common/raids/test_raids.txt": RAIDS,
    "common/units/air.txt": """sub_units = {
\tstrat_bomber = {
\t\ttype = strategic_bomber
\t\tneed = { large_plane_airframe = 1 }
\t}
\tfighter = {
\t\ttype = fighter
\t\tneed = { small_plane_airframe = 1 }
\t}
}
""",
    "common/units/infantry.txt": "sub_units = {\n\tinfantry = {\n\t\ttype = infantry\n\t}\n}\n",
    **{f"history/states/{sid}-S.txt":
       f"state = {{\n\tid = {sid}\n\tname = \"STATE_{sid}\"\n\thistory = {{ owner = {owner} }}\n"
       f"\tprovinces = {{ {' '.join(map(str, provs))} }}\n}}\n"
       for sid, (owner, provs) in STATES.items()},
}


#: #1322: where the map puts each state's air base and rocket site. State 1's air base stands on
#: province 12, not its lowest (11), as Sicily's stands on 1156, not 1009.
BASES = {(1, "air_base"): 12, (2, "air_base"): 21, (1, "rocket_site_spawn"): 11}


def write_raid_map(root, bases=None):
    """#1322: a one-row map, a 4x4 pixel block per province of STATES, and a buildings.txt that
    places ``bases`` ({(state, buildings.txt kind): province}) in the middle of the province's block."""
    import struct
    provinces = sorted(p for _o, provs in STATES.values() for p in provs)
    col = {p: i for i, p in enumerate(provinces)}
    width, height = 4 * len(provinces), 4
    stride = (width * 3 + 3) & ~3
    def colour(p):
        return (p * 3 % 256, p * 7 % 256, 100 + p % 100)
    row = b"".join(bytes(colour(provinces[x // 4])[::-1]) for x in range(width))
    body = (row + b"\0" * (stride - len(row))) * height
    head = struct.pack("<2sIHHI", b"BM", 54 + len(body), 0, 0, 54)
    info = struct.pack("<IiiHHIIiiII", 40, width, height, 1, 24, 0, len(body), 0, 0, 0, 0)
    (root / "map").mkdir(parents=True, exist_ok=True)
    (root / "map" / "provinces.bmp").write_bytes(head + info + body)
    (root / "map" / "definition.csv").write_text(
        "0;0;0;0;land;false;unknown;0\n" + "".join(
            f"{p};{';'.join(map(str, colour(p)))};land;false;plains;1\n" for p in provinces),
        encoding="utf-8")
    (root / "map" / "buildings.txt").write_text("".join(
        f"{sid};{kind};{4 * col[p] + 2}.00;10.00;1.00;0.00;0\n"
        for (sid, kind), p in (BASES if bases is None else bases).items()), encoding="utf-8")


@pytest.fixture
def index(tmp_path):
    for rel, text in FILES.items():
        path = tmp_path / "game" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    write_raid_map(tmp_path / "game")
    return IdentifierIndex.build(Playset.from_paths(tmp_path / "game"))


# --- the save ---------------------------------------------------------------------------------

#: id -> (owner, type, phase, victim, outcome)
RAID_ROWS = {
    500: ("GER", "nuclear_strike", "PREPARED", "ENG", ""),
    501: ("GER", "facility_strike", "PREPARING", "ENG", ""),
    502: ("GER", "facility_strike", "ENDED", "ENG", "SUCCESS"),
    503: ("GER", "facility_strike", "PREPARED", "SWE", ""),
    600: ("ENG", "facility_strike", "PREPARING", "GER", ""),
}


def _raid_block(rows: dict) -> str:
    out = "raids={\n\tcountries={\n"
    for tag in ("GER", "ENG"):
        out += f'\t\t{{\n\t\t\ttag="{tag}"\n\t\t\tpriority=1\n\t\t\traid_instance={{\n'
        for rid, (owner, rtype, phase, victim, outcome, *where) in rows.items():
            if owner != tag:
                continue
            out += (f"\t\t\t\t{{\n\t\t\t\t\tid={{ id={rid} type=84 }}\n\t\t\t\t\tphase=\"{phase}\"\n"
                    + (f'\t\t\t\t\toutcome="{outcome}"\n' if outcome else "")
                    + f'\t\t\t\t\ttype="{rtype}"\n\t\t\t\t\ttarget={{\n'
                      f'\t\t\t\t\t\tprovince={where[0] if where else 22}\n'
                      f'\t\t\t\t\t}}\n\t\t\t\t\tvictim_country="{victim}"\n\t\t\t\t}}\n')
        out += "\t\t\t}\n\t\t}\n"
    return out + "\t}\n}\n"


def make_save(rows=None, command_power=60.5, bombs=(2, 0)) -> str:
    rows = RAID_ROWS if rows is None else rows
    return (
        'HOI4txt\ndate="1942.7.1.1"\nplayer="POL"\n'
        "countries={\n"
        "\tGER={\n"
        f"\t\tcommand_power={command_power}\n"
        # #1332: amount is 1000 x bombs + progress; llmb_nukes is the game's count, the cross-check
        "\t\tnukes={\n"
        f"\t\t\t{{\n\t\t\t\tamount={1000 * (bombs[0] or 0) + 812.5}\n\t\t\t\tnukes_ready=0\n\t\t\t}}\n"
        "\t\t\t{\n\t\t\t\tamount=0\n\t\t\t\tnukes_ready=0\n\t\t\t}\n"
        "\t\t}\n"
        + (f"\t\tvariables={{\n\t\t\tllmb_nukes={bombs[0]}\n\t\t}}\n" if bombs[0] is not None else "")
        +
        '\t\twar_relation={\n\t\t\tfirst="GER"\n\t\t\tsecond="ENG"\n\t\t}\n'
        "\t\tunits={\n"
        "\t\t\tdivision={\n\t\t\t\tid={ id=16 type=51 }\n\t\t\t\tdivision_template_id={ id=7 type=52 }\n"
        "\t\t\t\tlocation=11\n\t\t\t}\n"
        "\t\t\tdivision={\n\t\t\t\tid={ id=17 type=51 }\n\t\t\t\tdivision_template_id={ id=8 type=52 }\n"
        "\t\t\t\tlocation=12\n\t\t\t}\n"
        "\t\t}\n"
        "\t}\n"
        "\tENG={\n\t\tcommand_power=10\n\t}\n"
        "}\n"
        "faction={\n\tmembers={ \"GER\" \"ITA\" }\n\tname=\"Axis\"\n}\n"
        "division_templates={\n"
        "\tdivision_template={\n\t\tid={ id=7 type=52 }\n\t\tname=\"Fallschirmjager\"\n"
        "\t\tcountry=\"GER\"\n\t\tregiments={\n"
        + "".join(f"\t\t\tparatrooper={{ x=0 y={y} }}\n" for y in range(4))
        + "\t\t}\n\t}\n"
        "\tdivision_template={\n\t\tid={ id=8 type=52 }\n\t\tname=\"Infanterie\"\n"
        "\t\tcountry=\"GER\"\n\t\tregiments={\n"
        + "".join(f"\t\t\tinfantry={{ x=0 y={y} }}\n" for y in range(2))
        + "\t\t}\n\t}\n"
        "}\n"
        "states={\n"
        "\t1={\n\t\tbuildings={\n\t\t\tair_base={\n\t\t\t\tlevel=3\n\t\t\t}\n"
        "\t\t\trocket_site={\n\t\t\t\tlevel=1\n\t\t\t}\n\t\t}\n\t\towner=\"GER\"\n\t}\n"
        "\t2={\n\t\tbuildings={\n\t\t\tair_base={\n\t\t\t\tlevel=5\n\t\t\t}\n\t\t}\n\t\towner=\"ENG\"\n\t}\n"
        "\t3={\n\t\tbuildings={\n\t\t\tair_base={\n\t\t\t\tlevel=1\n\t\t\t}\n\t\t}\n"
        "\t\towner=\"ENG\"\n\t\tcontroller=\"GER\"\n\t}\n"
        "\t4={\n\t\towner=\"ITA\"\n\t}\n"
        "\t5={\n\t\towner=\"SWE\"\n\t}\n"
        "}\n"
        "provinces={\n\t12={\n\t\tbuildings={\n\t\t\tnaval_base={\n\t\t\t\tlevel=2\n\t\t\t}\n\t\t}\n\t}\n}\n"
        "strategic_air={\n"
        "\tair_base={\n\t\tid={ id=4 type=65 }\n\t\tstate=1\n\t\tcapacity=200\n\t}\n"
        "\tair_base={\n\t\tid={ id=5 type=65 }\n\t\tstate=2\n\t\tcapacity=200\n\t}\n"
        "\tair_base={\n\t\tid={ id=9 type=65 }\n\t\tcarrier={ id=77 type=51 }\n\t\tcapacity=60\n"
        "\t\tcountries={\n\t\t\tid={ id=1 type=4713 }\n\t\t\tcountry=\"GER\"\n\t\t}\n\t}\n"
        "\tGER={\n"
        "\t\tair_wing_pool={\n\t\t\tid={ id=1 type=4713 }\n\t\t\tdefinition=strat_bomber\n"
        "\t\t\tair_base={ id=4 type=65 }\n"
        "\t\t\tair_wings={\n\t\t\t\tid={ id=30 type=69 }\n\t\t\t\tcount=80\n\t\t\t}\n"
        "\t\t\tair_wings={\n\t\t\t\tid={ id=31 type=69 }\n\t\t\t\tcount=5\n\t\t\t}\n"
        "\t\t}\n"
        "\t\tair_wing_pool={\n\t\t\tid={ id=2 type=4713 }\n\t\t\tdefinition=fighter\n"
        "\t\t\tair_base={ id=4 type=65 }\n"
        "\t\t\tair_wings={\n\t\t\t\tid={ id=32 type=69 }\n\t\t\t\tcount=100\n\t\t\t}\n"
        "\t\t}\n"
        "\t}\n"
        "\tENG={\n"
        "\t\tair_wing_pool={\n\t\t\tid={ id=3 type=4713 }\n\t\t\tdefinition=strat_bomber\n"
        "\t\t\tair_base={ id=5 type=65 }\n"
        "\t\t\tair_wings={\n\t\t\t\tid={ id=50 type=69 }\n\t\t\t\tcount=90\n\t\t\t}\n"
        "\t\t}\n"
        "\t}\n"
        "}\n"
        + _raid_block(rows)
        + 'checksum="abc"\n')


def ctx(index, tag="GER", **kw):
    return hooks.ViewContext(index, tag, "SOV", None, None, _text=make_save(**kw))


# --- (a) the raids view -----------------------------------------------------------------------


def test_1023_the_raids_view_lists_what_the_country_can_run_with_costs_and_units(index):
    out = projects_raids.raids_view(ctx(index), None)
    assert out["command_power"] == 60.5
    # #1265: the game's count for fission bombs. #1448: the second nukes block (amount 0) is the
    # thermonuclear count. #1332: GER's raid 500 (nuclear_strike, no nukes field yet) claims one
    # of the 2
    assert out["bombs"] == {"nuclear_bomb": 1, "thermonuclear_bomb": 0}
    rows = {r["id"]: r for r in out["types_with_a_unit_of_yours"]}
    # wing 30 (80 strategic bombers) qualifies for the nuclear strike and the facility strike;
    # division 16 (four paratrooper battalions) for the mine sabotage
    assert {"nuclear_strike", "facility_strike", "mine_sabotage_raid"} <= set(rows)
    assert rows["nuclear_strike"]["bombs"] == 1 and "short_of" not in rows["nuclear_strike"]
    assert rows["thermonuclear_strike"]["short_of"] == "a thermonuclear bomb"   # #1448
    assert rows["grand_raid"]["short_of"].endswith("command power")
    assert "nuclear_missile_strike" not in rows          # no missile of GER's
    assert [r["id"] for r in out["your_raids"]][:2] == [500, 501]
    assert "raid AI still runs" in out["raid_ai"]


def test_1023_a_raid_type_shows_its_targets_sources_and_the_units_that_qualify(index):
    one = projects_raids.raids_view(ctx(index), "nuclear_strike")
    assert one["target_kinds"] == {"province": "any"} and one["starts_from"] == ["air_base"]
    assert one["bombs_needed"] == 1 and one["bombs_in_stock"] == 1
    units = one["your_units_that_qualify"]
    assert [w["id"] for w in units["air_wings"]] == [30]       # not 31 (5 planes), not ENG's 50
    assert units["air_wings"][0] == {"id": 30, "definition": "strat_bomber", "planes": 80, "state": 1}
    # air bases in states GER controls (1, and 3 which it occupies), not ENG's state 2
    bases = one["your_sources"]["air_base"]
    assert sorted(s for states in bases["states_by_level"].values() for s in states) == [1, 3]
    assert bases["count"] == 2
    assert {k: one["command_power"][k] for k in ("needed", "you_have")} == {"needed": 20.0,
                                                                          "you_have": 60.5}
    para = projects_raids.raids_view(ctx(index), "mine_sabotage_raid")
    assert [d["id"] for d in para["your_units_that_qualify"]["divisions"]] == [16]
    assert para["target_kinds"] == {"state": True}


# --- (b) offered at raids=command only, refused without the DLL -------------------------------


def test_1023_the_raid_orders_are_offered_only_at_raids_command():
    commander = CP.resolve(environ={})
    assert commander.level("raids") == "command"
    assert {"plan_raid", "launch_raid", "cancel_raid", "raid_priority"} <= commander.offered_kinds()
    steer = CP.parse("standard")
    assert steer.level("raids") == "steer" and "raid_priority" in steer.offered_kinds()
    why = steer.refusal("plan_raid")
    assert why.startswith("plan_raid needs raids=command and this game's control profile has raids=steer")
    off = CP.parse("advisor")
    assert "game's AI's" in off.refusal("launch_raid") and "game's AI's" in off.refusal("raid_priority")
    # #1218: confirmed, so posted by default; an older unproven=raids is still taken
    assert "raids" not in CP.UNPROVEN
    assert commander.route_words().count("raids") == 1
    assert "raids-unproven" in CP.parse("commander,unproven=raids").route_words()
    assert commander.route_gap("raids", dll=True) == ""
    assert commander.route_gap("raids", dll=False) == "no command DLL is loaded in this game"


def test_1023_without_the_raid_route_the_orders_are_refused_with_the_reason(index):
    projects_raids.ROUTED.discard("GER")
    for name, args in (("plan_raid", {"type": "nuclear_strike", "target_province": 21, "air_wing": 30}),
                       ("launch_raid", {"raid": 500}), ("cancel_raid", {"raid": 501})):
        with pytest.raises(hooks.OrderError, match="carried only by the command DLL"):
            hooks.ORDERS[name].fn(args, "GER", index)
    assert live_routes.hidden(["plan_raid"])["plan_raid"].startswith("only the command DLL carries it")
    assert "not in this game" in projects_raids.raid_orders("GER")["plan_raid"]


def test_1023_with_the_raid_route_the_orders_compile_and_go_live(index, monkeypatch):
    monkeypatch.setattr(projects_raids, "ROUTED", {"GER"})
    monkeypatch.setattr(live_routes, "_COMMAND", set())
    lines = hooks.ORDERS["plan_raid"].fn({"type": "nuclear_strike", "target_province": 21,
                                           "air_wing": 30}, "GER", index)
    assert len(lines) == 1 and lines[0].startswith('log = "LLMB|v5|click|')
    with pytest.raises(hooks.OrderError, match="no raid type"):
        hooks.ORDERS["plan_raid"].fn({"type": "nope", "target_province": 21, "air_wing": 30}, "GER", index)
    with pytest.raises(hooks.OrderError, match="one unit"):
        hooks.ORDERS["plan_raid"].fn({"type": "nuclear_strike", "target_province": 21}, "GER", index)
    assert not live_routes.is_live("plan_raid")
    live_routes.carry_by_command(ORDERS)
    assert all(live_routes.is_live(k) for k in ORDERS)
    assert projects_raids.raid_orders("GER")["launch_raid"].startswith("launch a prepared raid")
    assert "plan_raid" in tools.kinds()


def test_1023_the_cli_wires_the_raid_route_for_the_three_orders(tmp_path, monkeypatch):
    from hoi4_harness import cli

    monkeypatch.setattr(projects_raids, "ROUTED", set())
    monkeypatch.setattr(live_routes, "_COMMAND", set())
    said = []
    delivery = Delivery("GER", None, enabled=False, queue=False)
    link = SimpleNamespace(channel=lambda: None, dll=Path("x.dll"))
    monkeypatch.setattr(cli, "_command_link", lambda args, run_dir, user, say: link)
    args = SimpleNamespace(command_route="raids-unproven", game_dir=str(tmp_path))
    got = cli._command_routes(args, "GER", delivery, None, tmp_path, tmp_path, said.append)
    routes = [delivery.command_routes[k] for k in ORDERS]
    assert isinstance(routes[0], deskcmd.RaidRoute) and routes[0] is routes[1] is routes[2]
    assert routes[0].unproven is True and "raids" not in got
    assert projects_raids.ROUTED == {"GER"} and live_routes.is_live("cancel_raid")
    assert any("plan_raid, launch_raid, cancel_raid, set_raid_risk and set_raid_auto_launch go "
               "through the command route" in s for s in said)
    # without the DLL: no route, and the orders stay refused
    monkeypatch.setattr(projects_raids, "ROUTED", set())
    monkeypatch.setattr(live_routes, "_COMMAND", set())
    monkeypatch.setattr(cli, "_command_link", lambda args, run_dir, user, say: None)
    delivery = Delivery("GER", None, enabled=False, queue=False)
    cli._command_routes(args, "GER", delivery, None, tmp_path, tmp_path, said.append)
    assert "plan_raid" not in delivery.command_routes and not projects_raids.ROUTED


# --- (c) the route: refused as the screen would, posted as its command, phase read back -------


class Game:
    """The DLL's side: takes a recipe as the DLL would, writes the save when asked, and keeps
    the raids the commands make."""

    def __init__(self, folder: Path, **save):
        self.autosave = folder / "autosave.hoi4"
        self.save = save
        self.rows = dict(RAID_ROWS)
        self.posted: list[tuple] = []
        self.tick, self.stamp = 0.0, 1_700_000_000
        self.guard = False

    def post_wait(self, recipe, timeout=5.0, **_kw):
        if recipe.ctor_rva == SAVE_FACTORY:
            self.autosave.write_text(make_save(rows=self.rows, **self.save), encoding="utf-8")
            self.stamp += 10
            os.utime(self.autosave, (self.stamp, self.stamp))
            return cmdchannel.Ack(1, posted=True)
        name = CTORS[recipe.ctor_rva]
        self.posted.append((name, recipe))
        if self.guard:
            return cmdchannel.Ack(1, posted=False, guard=True, check="wrapper")
        if name == CREATE:
            rtype = recipe.blob.split(b"\0")[0].decode()
            self.rows[510] = ("GER", rtype, "ASSEMBLING", "ENG", "", recipe.args[2])
        else:
            rid = int.from_bytes(recipe.blob[12:16], "little")
            owner, rtype, _phase, victim, _o, *_where = self.rows[rid]
            self.rows[rid] = (owner, rtype, "IN_PROGRESS", victim, "") if name == LAUNCH \
                else (owner, rtype, "ENDED", victim, "CANCELED")
        return cmdchannel.Ack(1, posted=True, check="wrapper")

    def clock(self):
        self.tick += 0.25
        return self.tick


def route(game, index, unproven=True):
    said = []
    r = deskcmd.RaidRoute("GER", lambda order, rule=None: pytest.fail("no mod route for raids"),
                          lambda: game, game.autosave, lambda: dict(INDEXES), index,
                          unproven=unproven, log=said.append, clock=game.clock, sleep=lambda s: None)
    r.said = said
    return r


def order(name, **args):
    return {"name": name, "arguments": args}


def test_1023_a_nuclear_strike_is_planned_launched_and_its_phase_read_back(tmp_path, index):
    game = Game(tmp_path)
    r = route(game, index)
    got = r(order("plan_raid", type="nuclear_strike", target_province=21, air_wing=30))
    assert isinstance(got, Delivered) and got.ok, got.text
    assert "next save shows raid 510 (nuclear_strike on province 21) assembling" in got.text
    name, recipe = game.posted[-1]
    assert name == CREATE and recipe.flags & cmdchannel.FLAG_RAID
    assert recipe.args[0] == INDEXES["GER"]
    target, source = recipe.args[1] & 0xFF, (recipe.args[1] >> 8) & 0xFF
    assert (target, source) == (0, 0)                     # a province target from an air base
    assert recipe.args[2] == 21 and recipe.args[3] == 12  # #1322: the province under state 1's base
    assert recipe.args[6] == 69 | 30 << 32                # air wing 30, handle type 69
    assert (recipe.args[1] >> 16) & 0xFF == 1 and (recipe.args[1] >> 32) == INDEXES["GER"]
    assert recipe.blob == b"nuclear_strike\0\0\0"
    got = r(order("launch_raid", raid=500))
    assert got.ok and "raid 500 in_progress" in got.text
    name, recipe = game.posted[-1]
    assert name == LAUNCH and recipe.blob[8:16] == (84).to_bytes(4, "little") \
        + (500).to_bytes(4, "little")
    got = r(order("cancel_raid", raid=501))
    assert got.ok and "raid 501 ended, canceled" in got.text
    assert game.posted[-1][0] == CANCEL


@pytest.mark.parametrize("name,args,why", [
    ("plan_raid", dict(type="nope", target_province=21, air_wing=30), "there is no raid type 'nope'"),
    ("plan_raid", dict(type="nuclear_strike", target_state=2, air_wing=30), "does not target a state"),
    ("plan_raid", dict(type="facility_strike", target_province=21, air_wing=30),
     "does not target a province"),
    ("plan_raid", dict(type="nuclear_strike", target_province=11, air_wing=30),
     "held by GER, you or your faction"),
    ("plan_raid", dict(type="nuclear_strike", target_province=41, air_wing=30),
     "held by ITA, you or your faction"),
    ("plan_raid", dict(type="nuclear_strike", target_province=21, air_wing=50), "air wing 50 is not yours"),
    ("plan_raid", dict(type="nuclear_strike", target_province=21, air_wing=31),
     "air wing 31 (5 strat_bomber) does not meet"),
    ("plan_raid", dict(type="nuclear_strike", target_province=21, air_wing=32),
     "air wing 32 (100 fighter) does not meet"),
    ("plan_raid", dict(type="mine_sabotage_raid", target_state=2, division=17, source_state=1),
     "division 17 (Infanterie) does not meet"),
    ("plan_raid", dict(type="nuclear_strike", target_province=21, air_wing=30, source_state=2),
     "state 2 is not controlled by you or your faction"),
    ("plan_raid", dict(type="nuclear_strike", target_province=21, air_wing=30, source="rocket_site"),
     "starts only from air_base"),
    ("plan_raid", dict(type="thermonuclear_strike", target_province=21, air_wing=30),
     "drops a thermonuclear bomb and you have 0 in stock"),          # #1448
    ("plan_raid", dict(type="grand_raid", target_province=21, air_wing=30),
     "takes 500 command power and you have 60.5"),
    ("plan_raid", dict(type="nuclear_strike", target_province=21, air_wing=30, division=16),
     "a raid takes one unit"),
    ("plan_raid", dict(type="nuclear_strike", target_province=22, air_wing=30),
     "you already have raid 500 (nuclear_strike) on province 22"),
    ("launch_raid", dict(raid=600), "raid 600 is ENG's, not yours"),
    ("launch_raid", dict(raid=501), "raid 501 is preparing; launch_raid takes a raid that is prepared"),
    ("launch_raid", dict(raid=503), "launched only at war with SWE"),
    ("launch_raid", dict(raid=999), "there is no raid 999"),
    ("cancel_raid", dict(raid=502), "raid 502 is ended"),
    ("cancel_raid", dict(raid=600), "raid 600 is ENG's"),
])
def test_1023_the_route_refuses_what_the_screen_would_refuse(tmp_path, index, name, args, why):
    game = Game(tmp_path)
    got = route(game, index)(order(name, **args))
    assert not got.ok and why in got.text, got.text
    assert not game.posted                                 # nothing reached the game


def test_1023_a_nuclear_strike_needs_a_bomb_for_the_launch_too(tmp_path, index):
    game = Game(tmp_path, bombs=(0, 0))
    got = route(game, index)(order("launch_raid", raid=500))
    assert not got.ok and "drops a nuclear bomb and you have 0 in stock" in got.text and not game.posted
    got = route(game, index)(order("plan_raid", type="nuclear_strike", target_province=21, air_wing=30))
    assert "you have 0 in stock" in got.text and not game.posted


def test_1023_static_layouts_post_nothing_without_unproven(tmp_path, index):
    from hoi4_harness import cmdchannel

    lay = cmdchannel.load_layouts()
    static = {**lay, "commands": {**lay["commands"], "CExecuteRaidCommand": {
        **lay["commands"]["CExecuteRaidCommand"], "status": "static"}}}
    game = Game(tmp_path)
    r = route(game, index, unproven=False)
    r.layouts = static
    got = r(order("launch_raid", raid=500))
    # #1359: what is true: the raid orders are switched off in this setup, and how to switch them on
    assert not got.ok and "raids orders are switched off in this setup" in got.text
    assert "--command-route raids-unproven" in got.text and "no other route" in got.text
    assert not game.posted


def test_1023_the_games_own_check_is_said(tmp_path, index):
    game = Game(tmp_path)
    game.guard = True
    got = route(game, index)(order("cancel_raid", raid=501))
    assert not got.ok and got.guard and "refused by the game's own check" in got.text


# --- a real 1942 rig save, when this PC has one --------------------------------------------------

RIG_SAVE = Path("C:/dev/hoi4-rehearse/user/save games/PERCEP_ger_1942.hoi4")
INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")


@pytest.mark.skipif(not (RIG_SAVE.exists() and INSTALL.exists()),
                    reason="needs the rig's 1942 save and the HOI4 install (read only)")
def test_1023_a_real_1942_save_reads_ger_raids_screen():
    from hoi4_harness import baked

    index = baked.offline_channel(INSTALL, "GER").index
    text = RIG_SAVE.read_text(encoding="utf-8", errors="replace")
    view = projects_raids.raids(projects_raids.S.SaveScan(text), index, "GER", None)
    assert isinstance(view["bombs"]["thermonuclear_bomb"], int)         # #1448: a count now
    assert view["command_power"] >= 0 and view["types_with_a_unit_of_yours"]

    w = raid_plan.world(text, "GER")
    assert len(w.wings) > 5 and len(w.divisions) > 50
    assert all(r.phase in raid_plan.PHASES for r in w.raids)
    assert {"ENG", "SOV"} <= w.enemies and "ITA" in w.faction
    # the paratroopers of the save qualify for a paratrooper raid
    one = projects_raids.raids(projects_raids.S.SaveScan(text), index, "GER", "mine_sabotage_raid")
    assert one["your_units_that_qualify"]["divisions"]
