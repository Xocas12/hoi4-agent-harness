"""A fake hoi4.exe memory image for the memory route's tests (#574): an image header with a PE
timestamp, the game-state root, countries, operations, timed decisions, battles and a combat
manager, laid out by the offsets the test chooses; and the text save of the same moment."""

from __future__ import annotations

import copy
import struct

from hoi4_harness import memsight

BASE = 0x7FF6_1000_0000
HEAP = 0x0200_0000_0000
STAMP = 1797266916


class FakeMem:
    """Sparse process memory: image blocks (not listed by ``regions``) and one heap region.
    It counts reads and has no ``write`` at all."""

    def __init__(self, stamp: int = STAMP):
        head = bytearray(0x400)
        head[:2] = b"MZ"
        struct.pack_into("<I", head, 0x3C, 0x80)
        head[0x80:0x84] = b"PE\0\0"
        struct.pack_into("<I", head, 0x88, stamp)
        self.image: dict[int, bytearray] = {BASE: head}
        self.heap = bytearray()
        self.reads = 0

    def image_bases(self) -> list[int]:
        return [0x7FF6_0000_0000, BASE]          # another module first: it has no PE header here

    def regions(self) -> list[tuple[int, int]]:
        return [(HEAP, len(self.heap))]

    def read(self, address: int, size: int) -> bytes:
        self.reads += 1
        if HEAP <= address < HEAP + len(self.heap):
            return bytes(self.heap[address - HEAP:address - HEAP + size])
        for start, block in self.image.items():
            if start <= address < start + len(block):
                return bytes(block[address - start:address - start + size])
        return b""

    # --- building ---------------------------------------------------------------------------

    def alloc(self, size: int) -> int:
        size += -size % 16
        at = HEAP + len(self.heap)
        self.heap += bytes(size)
        return at

    def put(self, address: int, fmt: str, *values) -> None:
        struct.pack_into(fmt, self.heap, address - HEAP, *values)

    def global_ptr(self, rva: int, value: int) -> None:
        self.image[BASE + rva - rva % 0x1000] = block = bytearray(0x1000)
        struct.pack_into("<Q", block, rva % 0x1000, value)


def fx64(value: float) -> int:
    return int(round(value * 100000))


#: Where the fake keeps what the table does not derive (the calibration has to find these).
TAG_TEXT, CONVOYS = 0x28, 0x400
OP_ID, OP_DAYS, OP_TARGET = 0x30, 0x48, 0x50
TD_DECISION, DECISION_NAME = 0x20, 0x40
UNIT_ID, UNIT_OWNER, UNIT_PROVINCE, UNIT_SUPPLY, UNIT_ORG = 0x8, 0x1C, 0x20, 0x60, 0x64
PROJECTS, PR_ID, PR_PROGRESS, PR_PHASE = 0x90, 0x8, 0x30, 0x38
LC_ID, LC_PROVINCE, LC_HOURS, LC_ATT, LC_DEF, SIDE_TAG = 0x10, 0x40, 0x44, 0x60, 0x68, 0x24
MANAGER_LIST = 0x30

WORLD = {
    "GER": {"pp": 123.45678, "cp": 31.39279, "fuel": 126562.54837, "max_fuel": 246000.0, "convoys": 63,
            "projects": [(1, "sp_air_helicopter", 100.0, 0.0), (2, "sp_land_flamethrower_tank", 62.5, 45.045),
                         (3, "sp_nuclear_reactor", 12.25, 3.5)],
            "units": [(16, 9479, 85.597, 96.05), (17, 9318, 40.688, 99.132), (18, 3364, 17.909, 65.03)],
            "ops": [(83700, "operation_infiltrate_civilian", 175, "ENG"),
                    (83456, "operation_boost_resistance", 107, "SOV")],
            "missions": [("GER_mefo_bills_mission", 166, "active"),
                         ("GER_barbarossa_mission", 41, "active")]},
    "SOV": {"pp": 9.76942, "cp": 18.35708, "fuel": 500.5, "max_fuel": 9000.0, "convoys": 12,
            "projects": [(1, "sp_air_helicopter", 7.125, 1.0), (2, "sp_land_flamethrower_tank", 0.0, 0.0)],
            "units": [(40, 3409, 99.0, 12.5)],
            "ops": [(88891, "operation_infiltrate_armed_forces_army", 161, "GER")],
            "missions": [("SOV_constitution_mission", 12, "active")]},
    "ENG": {"pp": 55.00001, "cp": 2.06558, "fuel": 77000.25, "max_fuel": 80000.0, "convoys": 410,
            "ops": [], "missions": []},
    "FRA": {"pp": 0.5, "cp": 7.75, "fuel": 31.0, "max_fuel": 1500.0, "convoys": 88, "ops": [],
            "missions": [("FRA_disjointed_government_mission", 300, "active")]},
}
BATTLES = [(19980, 9934, 85, "GER", "SOV"), (19991, 3409, 12, "SOV", "GER"), (20001, 6521, 3, "ENG", "FRA"),
           (20002, 11370, 40, "GER", "FRA")]


def earlier() -> tuple[dict, list]:
    """The same game some weeks before :data:`WORLD`: other numbers everywhere, operations in two
    more countries, one division and one battle that are gone by then and one of each not yet
    there. A second calibration round only counts for what changed between the two."""
    world = copy.deepcopy(WORLD)
    for n, c in enumerate(world.values(), start=1):
        c["pp"], c["cp"], c["fuel"] = c["pp"] + 3.5 * n, c["cp"] + 1.25 * n, c["fuel"] + 100.0 * n
        c["max_fuel"], c["convoys"] = c["max_fuel"] + 500.0 * n, c["convoys"] + 7 * n
        c["missions"] = [(name, days + 20 + n, state) for name, days, state in c["missions"]]
        c["projects"] = [(i, name, max(0.0, p - 5.0 - n), ph + 1.5)
                         for i, name, p, ph in c.get("projects", ())]
    world["ENG"]["ops"] = [(70001, "operation_rescue_operative", 50, "GER")]
    world["FRA"]["ops"] = [(70002, "operation_boost_resistance", 61, "GER")]
    world["GER"]["ops"] = [(83700, "operation_infiltrate_civilian", 140, "ENG")]
    world["GER"]["units"] = [(16, 9480, 91.25, 80.5), (17, 9318, 55.5, 70.25), (15, 3300, 33.125, 44.0)]
    world["SOV"]["units"] = [(40, 3410, 60.0, 30.5), (41, 3411, 10.5, 20.75)]
    world["ENG"]["units"] = [(60, 6000, 77.0, 88.0)]
    battles = [(19980, 9934, 61, "GER", "SOV"), (19700, 3300, 30, "FRA", "GER"),
               (19701, 6000, 9, "ENG", "SOV")]
    return world, battles


def offsets(table: memsight.Table) -> dict:
    """The derived offsets the fake follows, read from the table itself."""
    def at(cls, name):
        return memsight.path_of(table.field(cls, name))

    return {"root": memsight.hexint(table.root("game_state")["rva"]),
            "countries": at("game_state", "countries"), "pp": at("country", "political_power"),
            "cp": at("country", "command_power"), "fuel": at("country", "fuel"),
            "max_fuel": at("country", "fuel_capacity"), "ops": at("country", "operations"),
            "missions": at("country", "missions"), "days": at("timed_decision", "days_left"),
            "state": at("timed_decision", "state")}


def build(table: memsight.Table, world: dict | None = None, battles=None, *, stamp: int = STAMP,
          index_base: int = 1) -> tuple[FakeMem, dict]:
    """A fake game holding ``world`` and ``battles``. Returns the memory and the addresses made
    (``{"countries": {tag: address}, "battles": [...], "manager", "root"}``)."""
    world = WORLD if world is None else world
    battles = BATTLES if battles is None else battles
    off = offsets(table)
    mem = FakeMem(stamp)
    made: dict = {"countries": {}, "battles": [], "ops": {}, "missions": {}}
    order = list(world)

    def vt(cls):
        return BASE + table.vtable_rva(cls)

    def obj(cls, size):
        p = mem.alloc(size)
        mem.put(p, "<Q", vt(cls))
        return p

    def array(where: int, items: list[int]) -> None:
        data = mem.alloc(8 * max(1, len(items)))
        for i, p in enumerate(items):
            mem.put(data + 8 * i, "<Q", p)
        mem.put(where, "<QiI", data, len(items) + 2, len(items))

    def sub(owner: int, path) -> int:
        """Make the sub-objects a path walks through; the address of its last step."""
        at = owner
        for step in path[:-1]:
            nxt = mem.alloc(0x400)
            mem.put(at + step, "<Q", nxt)
            at = nxt
        return at + path[-1]

    mem.alloc(0x100)                                    # nothing lives at the heap's first byte
    for tag, c in world.items():
        p = obj("country", 0x1800)
        made["countries"][tag] = p
        mem.put(p + TAG_TEXT, "<4s", tag.encode())
        mem.put(p + CONVOYS, "<i", c["convoys"])
        mem.put(sub(p, off["pp"]), "<q", fx64(c["pp"]))
        mem.put(sub(p, off["cp"]), "<q", fx64(c["cp"]))
        fuel = sub(p, off["fuel"])
        mem.put(fuel, "<q", fx64(c["fuel"]))
        mem.put(fuel - off["fuel"][-1] + off["max_fuel"][-1], "<q", fx64(c["max_fuel"]))
    for tag, c in world.items():
        p = made["countries"][tag]
        ops = []
        for ident, _name, days, target in c["ops"]:
            o = obj("operation", 0x200)
            mem.put(o + OP_ID, "<i", ident)
            mem.put(o + OP_DAYS, "<i", days)
            mem.put(o + OP_TARGET, "<i", order.index(target) + index_base)
            mem.put(o + 0x80, "<i", 2)
            ops.append(o)
        array(sub(p, off["ops"]), ops)
        made["ops"][tag] = ops
        timed = []
        for name, days, state in c["missions"]:
            d = obj("decision", 0x100)
            text = name.encode()
            body = mem.alloc(len(text) + 1)
            mem.heap[body - HEAP:body - HEAP + len(text)] = text
            mem.put(d + DECISION_NAME, "<QQQQ", body, 0, len(text), len(text) + 15)
            t = obj("timed_decision", 0x80)
            mem.put(t + TD_DECISION, "<Q", d)
            mem.put(t + off["days"][-1], "<i", days)
            mem.put(t + off["state"][-1], "<i", 0 if state == "active" else 3)
            timed.append(t)
        array(sub(p, off["missions"]), timed)
        made["missions"][tag] = timed
        status = mem.alloc(0x400)
        mem.put(p + 0xFA8, "<Q", status)
        projects = []
        for ident, _name, progress, phase in c.get("projects", ()):
            j = obj("project", 0x200)
            mem.put(j + PR_ID, "<i", ident)
            mem.put(j + PR_PROGRESS, "<i", int(round(progress * 1000)))
            mem.put(j + PR_PHASE, "<i", int(round(phase * 1000)))
            projects.append(j)
        lst = mem.alloc(8 * max(1, len(projects)))
        for i, j in enumerate(projects):
            mem.put(lst + 8 * i, "<Q", j)
        mem.put(status + PROJECTS, "<QQQ", lst, lst + 8 * len(projects), lst + 8 * len(projects))
    made["units"] = []
    for tag, c in world.items():
        for ident, province, supply, org in c.get("units", ()):
            u = obj("unit", 0x400)
            mem.put(u + UNIT_ID, "<i", ident)
            mem.put(u + UNIT_OWNER, "<i", order.index(tag) + index_base)
            mem.put(u + UNIT_PROVINCE, "<i", province)
            mem.put(u + UNIT_SUPPLY, "<ii", int(round(supply * 1000)), int(round(org * 1000)))
            made["units"].append(u)
    for ident, province, hours, att, dfn in battles:
        b = obj("land_combat", 0x400)
        mem.put(b + LC_ID, "<ii", ident, 62)
        mem.put(b + LC_PROVINCE, "<i", province)
        mem.put(b + LC_HOURS, "<i", hours)
        for where, tag in ((LC_ATT, att), (LC_DEF, dfn)):
            side = obj("land_combatant", 0x300)
            mem.put(side + SIDE_TAG, "<i", order.index(tag) + index_base)
            mem.put(b + where, "<Q", side)
        made["battles"].append(b)
    manager = obj("combat_manager", 0x200)
    lst = mem.alloc(8 * max(1, len(battles)))
    for i, b in enumerate(made["battles"]):
        mem.put(lst + 8 * i, "<Q", b)
    mem.put(manager + MANAGER_LIST, "<QQQ", lst, lst + 8 * len(battles), lst + 8 * len(battles))
    made["manager"] = manager
    root = obj("game_state", 0x400)
    table_at = [0] * index_base + [made["countries"][t] for t in order]
    array(root + off["countries"][-1], table_at)
    mem.global_ptr(off["root"], root)
    made["root"] = root
    return mem, made


def save_text(world: dict | None = None, battles=None, date: str = "1941.6.22.12") -> str:
    """The text save of the same moment, in the layout savescan and battles read."""
    world = WORLD if world is None else world
    battles = BATTLES if battles is None else battles
    out = ["HOI4txt", 'player="GER"', f'date="{date}"', "countries={"]
    for tag, c in world.items():
        out += [f"\t{tag}={{", "\t\tpolitics={", f"\t\t\tpolitical_power={c['pp']:.5f}", "\t\t}",
                f"\t\tcommand_power={c['cp']:.5f}", "\t\tfuel_status={", f"\t\t\tfuel={c['fuel']:.5f}",
                f"\t\t\tmax_fuel={c['max_fuel']:.5f}", "\t\t}", "\t\tconvoys={", "\t\t\tequipment={",
                "\t\t\t\tequipment={", "\t\t\t\t\tid={ id=1 type=70 }", f"\t\t\t\t\tamount={c['convoys']}",
                "\t\t\t\t}", "\t\t\t}", "\t\t}", "\t\toperations={", "\t\t\tpriority=2"]
        if c["ops"]:
            out.append("\t\t\trunning={")
            for ident, name, days, target in c["ops"]:
                out += [f"\t\t\t\t{name}={{", f"\t\t\t\t\tid={{ id={ident} type=4713 }}",
                        f"\t\t\t\t\tduration={days}", f'\t\t\t\t\ttarget="{target}"', "\t\t\t\t}"]
            out.append("\t\t\t}")
        out += ["\t\t}", "\t\tdecision_status={"]
        for name, days, state in c["missions"]:
            out += ["\t\t\tactive_timed_decision={", f'\t\t\t\tdecision="{name}"', f"\t\t\t\tdays={days}",
                    f"\t\t\t\tstate={state}", "\t\t\t}"]
        out += ["\t\t}", "\t\tprogram_status={", "\t\t\tproject_pool={", "\t\t\t\tproject={"]
        for ident, name, progress, phase in c.get("projects", ()):
            out += [f"\t\t\t\t\t{name}={{", f"\t\t\t\t\t\tid={{ id={ident} type=86 }}",
                    "\t\t\t\t\t\tprogress={", "\t\t\t\t\t\t\tcurrent_state=0",
                    "\t\t\t\t\t\t\tprototype_state={", f"\t\t\t\t\t\t\t\tproject_progress={progress:.3f}",
                    "\t\t\t\t\t\t\t\titerations=0", f"\t\t\t\t\t\t\t\tphase_progress={phase:.3f}",
                    "\t\t\t\t\t\t\t}", "\t\t\t\t\t\t}", "\t\t\t\t\t}"]
        out += ["\t\t\t\t}", "\t\t\t}", "\t\t}", "\t\tunits={"]
        for ident, province, supply, org in c.get("units", ()):
            out += ["\t\t\tdivision={", f"\t\t\t\tid={{ id={ident} type=51 }}",
                    f"\t\t\t\tlocation={province}", f"\t\t\t\tarmy_current_supply_ratio={supply:.3f}",
                    f"\t\t\t\torganisation={org:.3f}", "\t\t\t}"]
        out += ["\t\t}", "\t}"]
    out += ["}", "faction={", "}", "combat={"]
    for ident, province, hours, att, dfn in battles:
        out += ["\tland_combat={", f"\t\tid={{ id={ident} type=62 }}", f"\t\tlocation={province}",
                f"\t\tduration={hours}"]
        for side, tag in (("attacker", att), ("defender", dfn)):
            out += [f"\t\t{side}={{", "\t\t\tunit={ id=1 type=51 }", "\t\t\tweighted_participants={", "",
                    f'\t\t\t\t{{ "{tag}"', " 31807}", "\t\t\t}", "\t\t}"]
        out.append("\t}")
    out += ["}", ""]
    return "\n".join(out)


def committed() -> memsight.Table:
    """A private copy of the packaged table (tests change statuses)."""
    table = memsight.Table.load(memsight.DATA)
    return memsight.Table(copy.deepcopy(table.doc))
