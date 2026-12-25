"""#574: live sight by memory read. A fake memory image stands for hoi4.exe: the scanner and the
reader find and read its objects, the committed table confirms nothing, the look shows memory only
where a field is confirmed, and the calibration confirms, refutes and searches against a save."""

from __future__ import annotations

import copy
import struct
from pathlib import Path

import pytest

import memsight_helpers as H
from hoi4_harness import memcal, memsight, world_sight
from hoi4_harness.plat import gamepaths

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "live-sight.md"
PLAYSET = memsight.playset_key(H.WORLD)
SUBJECTS = {  # what the issue asks the table to carry: class -> fields
    "country": ("political_power", "fuel", "convoys", "command_power", "operations", "missions", "projects"),
    "land_combat": ("id", "province", "duration_hours", "attacker", "defender", "progress"),
    "operation": ("id", "duration_days", "target", "state"),
    "timed_decision": ("days_left", "state", "name"),
    "unit": ("id", "owner", "supply_ratio"),
    "project": ("id", "progress"),
}


UNITS = ("GER", "SOV", "ENG")


def calibrated(rounds: int = 2):
    """The committed table after calibration on the fake game: with two rounds, first the game
    some weeks earlier (other values, other objects), then the game as ``H.WORLD`` has it. The
    image returned is the later one."""
    table = H.committed()
    if rounds == 2:
        world, battles = H.earlier()
        before, _ = H.build(table, world, battles)
        memcal.run_round(before, table, H.save_text(world, battles, date="1941.5.1.12"), today="2026-12-25",
                         unit_tags=UNITS)
    mem, made = H.build(table)
    memcal.run_round(mem, table, H.save_text(), today="2026-12-25", unit_tags=UNITS)
    return table, mem, made


def status(table, cls, name):
    return table.field(cls, name)["status"]


def sight(mem, table, **kw):
    return memsight.MemSight(mem, table, threaded=False, playset=PLAYSET, **kw)


def look(mem, table, tag="GER"):
    def post(name, args, timeout_s):
        raise AssertionError("a screen look posts nothing")

    ms = sight(mem, table)
    return world_sight.LiveSight(tag, post, lambda seq: None, memory=lambda: ms), ms


def fallback(view, ident):
    return {"view": view, "save_date": "1941.6.1"}


# --- (1) the scanner and the reader -------------------------------------------------------------


def test_574_scan_finds_every_object_of_a_class_at_8_byte_alignment():
    table = H.committed()
    mem, made = H.build(table)
    vt = H.BASE + table.vtable_rva("land_combat")
    odd = mem.alloc(32)
    mem.heap[odd - H.HEAP + 4:odd - H.HEAP + 12] = struct.pack("<Q", vt)       # misaligned: not an object
    found = memsight.scan_instances(mem, {vt: "land_combat", H.BASE + table.vtable_rva("country"): "country"},
                                    chunk=0x1000)
    assert found["land_combat"] == made["battles"]
    assert found["country"] == list(made["countries"].values())


def test_574_negative_control_a_freed_object_whose_vtable_was_overwritten_is_not_found():
    table = H.committed()
    mem, made = H.build(table)
    vt = H.BASE + table.vtable_rva("land_combat")
    assert made["battles"][1] in memsight.scan_instances(mem, {vt: "land_combat"})["land_combat"]
    mem.put(made["battles"][1], "<Q", 0x0000_0200_DEAD_BEE8)                   # the allocator's free link
    assert memsight.scan_instances(mem, {vt: "land_combat"})["land_combat"] == \
        [b for i, b in enumerate(made["battles"]) if i != 1]


def test_574_countries_are_reached_from_the_global_root():
    table = H.committed()
    mem, made = H.build(table)
    base = memsight.find_base(mem, table.timestamp)
    assert base == H.BASE
    reader = memsight.Reader(memsight.ReadOnly(mem), table, base, order=list(H.WORLD), strict=False)
    assert reader.root() == made["root"]
    assert reader.country_map() == made["countries"]
    assert reader.value(made["countries"]["SOV"], "country", "political_power") == pytest.approx(9.76942)
    strict = memsight.Reader(memsight.ReadOnly(mem), table, base, order=list(H.WORLD))
    assert strict.root() is None and strict.country("SOV") is None     # nothing is confirmed as committed


def test_574_the_reader_cannot_write():
    assert not hasattr(memsight.ReadOnly(H.FakeMem()), "write")

    class Writable(H.FakeMem):
        def write(self, address, data):
            raise AssertionError("the memory route wrote to the game")

    table = H.committed()
    built, _made = H.build(table)
    mem = Writable()
    mem.image, mem.heap = built.image, built.heap
    memcal.run_round(mem, table, H.save_text(), today="t", unit_tags=("GER", "SOV"))
    for key in memsight.VIEWS:
        sight(mem, table).view(key, "GER")


# --- (2) the table ------------------------------------------------------------------------------


def test_574_the_committed_table_has_every_subject_and_confirms_nothing():
    table = memsight.Table.load(memsight.DATA)
    assert table.timestamp and not table.any_confirmed()
    assert all(rd["status"] != memsight.CONFIRMED for rd in table.doc["roots"].values())
    for cls, names in SUBJECTS.items():
        for name in names:
            assert table.field(cls, name) is not None, f"{cls}.{name} is not in the table"
    for cls, kl in table.classes.items():
        assert (kl.get("instances") or {}).get("status") != memsight.CONFIRMED
        for name, fd in kl["fields"].items():
            where = f"{cls}.{name}"
            assert fd["status"] in memsight.STATUSES, where
            assert fd.get("derived"), f"{where} does not say how it is known"
            if fd.get("at"):
                assert fd["status"] == "unconfirmed" and fd.get("type") in memsight.TYPES, where
                assert fd.get("confidence") in ("high", "medium", "low"), where
            else:
                assert fd["status"] == "unknown" and not fd.get("type"), where
    assert "supply per state or province" in table.doc["not_reached"]


def test_574_vtable_rvas_match_the_executable_when_it_is_here():
    exe = gamepaths.WINDOWS_DEFAULT / "hoi4.exe"
    if not exe.is_file():
        pytest.skip("hoi4.exe is not on this machine")
    data = exe.read_bytes()
    table = memsight.Table.load(memsight.DATA)
    if memcal.cmdmap.read_image(data).timestamp != table.timestamp:
        pytest.skip("the installed hoi4.exe is another build than the table's")
    assert memcal.check_vtables(table, data) == []


# --- (3) the look -------------------------------------------------------------------------------


def test_574_with_the_committed_table_every_look_is_the_save_fallback_and_nothing_is_read():
    table = H.committed()
    mem, _made = H.build(table)
    mem.reads = 0
    live, ms = look(mem, table)
    for word, view in (("battles", "battles"), ("supply", "supply"), ("operations", "intel"),
                       ("missions", "politics"), ("projects", "projects")):
        out = live.look(word, fallback=fallback)
        assert out["live"] is False and out["as_of"] == "save of 1941.6.1", word
        assert out["screen"]["view"] == view and "rows" not in out
        assert "no memory offset is confirmed for this build" in out["memory"]
    assert ms.state == "unconfirmed" and mem.reads == 0 and ms.scans == 0


def test_574_a_confirmed_table_answers_from_memory_and_names_what_it_could_not():
    table, mem, _made = calibrated()
    live, ms = look(mem, table)
    out = live.look("battles", fallback=fallback)
    assert out["live"] is True and out["source"].startswith("memory read")
    assert out["as_of"].startswith("now (the engine's own values, read 0.0 s ago")
    assert {"id": 19980, "province": 9934, "duration_hours": 85, "attacker": "GER", "defender": "SOV"} \
        in out["rows"]
    assert out["not_confirmed"].startswith("phase, progress: not read from memory")
    assert out["save_screen"] == {"view": "battles", "save_date": "1941.6.1"}
    assert out["save_screen_as_of"] == "save of 1941.6.1"
    missions = live.look("missions", fallback=fallback)
    assert missions["rows"] == [{"name": "GER_mefo_bills_mission", "days_left": 166},
                                {"name": "GER_barbarossa_mission", "days_left": 41}]
    supply = live.look("supply", fallback=fallback)
    assert [r["supply_ratio"] for r in supply["rows"]] == [85.597, 40.688, 17.909]
    assert "the list of objects is from a scan" in supply["as_of"] and "save_screen" not in supply
    assert ms.state == "ready"


def test_574_negative_control_the_same_bytes_unconfirmed_are_not_shown():
    table, mem, _made = calibrated()
    for name in ("province", "attacker", "defender", "id", "duration_hours"):
        table.field("land_combat", name)["status"] = "candidate"
    out = look(mem, table)[0].look("battles", fallback=fallback)
    assert out["live"] is False and "rows" not in out and out["as_of"] == "save of 1941.6.1"
    assert "not confirmed for this build" in out["memory"] and "province" in out["memory"]
    one = copy.deepcopy(table.doc)                      # a single needed field short is enough
    table2 = memsight.Table(one)
    for name in ("province", "defender", "id", "duration_hours"):
        table2.field("land_combat", name)["status"] = memsight.CONFIRMED
    out = look(mem, table2)[0].look("battles", fallback=fallback)
    assert out["live"] is False and "attacker" in out["memory"]


def test_574_the_own_top_bar_gets_the_exact_numbers_only_when_confirmed():
    table, mem, _made = calibrated()
    answer = world_sight.Answer({"countries": [{"of": "GER"}], "wars": [], "date": "1941.6.22.12"}, None, 0.0)
    live, _ms = look(mem, table)
    live.ask = lambda short, args, peek=False: answer
    out = live.look("me")
    assert out["exact"]["political_power"] == pytest.approx(123.45678)
    assert out["exact"]["fuel"] == pytest.approx(126562.54837) and out["exact"]["convoys"] == 63
    assert out["exact"]["source"].startswith("memory read") and "not_in_this_answer" not in out
    table.field("country", "fuel")["status"] = "unconfirmed"
    live, _ms = look(mem, table)
    live.ask = lambda short, args, peek=False: answer
    out = live.look("me")
    assert "fuel" not in out["exact"] and out["not_in_this_answer"].startswith("fuel: the top bar's daily")
    live, _ms = look(mem, H.committed())                 # nothing confirmed: as before #574
    live.ask = lambda short, args, peek=False: answer
    out = live.look("me")
    assert "exact" not in out and out["not_in_this_answer"].startswith("political power, fuel")
    assert "no memory offset is confirmed" in out["memory"]


# --- (4) own country only -----------------------------------------------------------------------


def test_574_memory_views_answer_about_the_own_country_only():
    table, mem, _made = calibrated()
    ms = sight(mem, table)
    ger = ms.view("battles", "GER")["rows"]
    assert {r["id"] for r in ger} == {19980, 19991, 20002}            # 20001 is ENG against FRA
    assert ms.view("battles", "ENG")["rows"] == [{"id": 20001, "province": 6521, "duration_hours": 3,
                                                  "attacker": "ENG", "defender": "FRA"}]
    assert [r["id"] for r in ms.view("operations", "GER")["rows"]] == [83700, 83456]
    assert [r["id"] for r in ms.view("operations", "SOV")["rows"]] == [88891]
    assert [r["id"] for r in ms.view("supply", "SOV")["rows"]] == [40]
    assert ms.view("top", "FRA")["rows"][0]["political_power"] == 0.5
    assert ms.view("top", "JAP") == {"ok": False, "not_confirmed": [],
                                     "why": "JAP was not found in the game's country table"}


def test_574_a_list_entry_that_is_not_its_class_drops_the_whole_list():
    table, mem, made = calibrated()
    ms = sight(mem, table)
    assert ms.view("operations", "GER")["ok"]
    mem.put(made["ops"]["GER"][0], "<Q", 0x0000_0200_DEAD_BEE8)
    got = ms.view("operations", "GER")
    assert got["ok"] is False and "did not read as a list" in got["why"]


# --- (5) another build --------------------------------------------------------------------------


def test_574_a_table_for_another_build_turns_the_route_off():
    table, _mem, _made = calibrated()
    other, _ = H.build(table, stamp=H.STAMP + 1)                      # the game was updated
    live, ms = look(other, table)
    out = live.look("battles", fallback=fallback)
    assert out["live"] is False and "another build" in out["memory"] and "rows" not in out
    assert ms.state == "failed" and ms.scans == 0
    with pytest.raises(memcal.CalibrationError, match="another build"):
        memcal.run_round(other, table, H.save_text(date="1941.7.1.1"))


def test_574_the_switch_turns_the_route_off(monkeypatch):
    table, mem, _made = calibrated()
    monkeypatch.setenv(memsight.ENV_SWITCH, "0")
    assert sight(mem, table).view("top", "GER") == {"ok": False, "why": "switched off (HOI4_MEMSIGHT=0)"}


# --- (6) the calibration ------------------------------------------------------------------------


def test_574_a_round_confirms_what_agrees_with_the_save_and_finds_unknown_offsets():
    table, _mem, _made = calibrated(rounds=1)
    for name in ("political_power", "command_power", "fuel", "fuel_capacity"):
        assert status(table, "country", name) == "confirmed", name
    assert table.root("game_state")["status"] == "confirmed"
    assert status(table, "game_state", "countries") == "confirmed"
    assert table.doc["image"]["tag_order"] == {"tags": list(H.WORLD), "playset": PLAYSET}
    found = {("country", "tag_text"): ([H.TAG_TEXT], "char4"), ("country", "convoys"): ([H.CONVOYS], "i32"),
             ("operation", "id"): ([H.OP_ID], "i32"), ("operation", "target"): ([H.OP_TARGET], "tag"),
             ("land_combat", "province"): ([H.LC_PROVINCE], "i32"),
             ("land_combat", "attacker"): ([H.LC_ATT, H.SIDE_TAG], "tag"),
             ("land_combat", "defender"): ([H.LC_DEF, H.SIDE_TAG], "tag"),
             ("timed_decision", "name"): ([H.TD_DECISION, H.DECISION_NAME], "str"),
             ("project", "progress"): ([H.PR_PROGRESS], "fixed32"),
             ("unit", "supply_ratio"): ([H.UNIT_SUPPLY], "fixed32")}
    for (cls, name), (at, typ) in found.items():
        fd = table.field(cls, name)
        assert (fd["status"], fd["at"], fd["type"]) == ("confirmed", [hex(x) for x in at], typ), (cls, name)
    listed = table.klass("land_combat")["instances"]
    assert (listed["status"], listed["route"], listed["holder"], listed["field"]) == \
        ("confirmed", "holder", "combat_manager", "land_combat_list")
    assert listed["evidence"]["distinct"] == 4                          # four battles, by id
    assert table.field("combat_manager", "land_combat_list")["at"] == [hex(H.MANAGER_LIST)]
    assert table.field("country", "projects")["at"] == ["0xfa8", hex(H.PROJECTS)]
    # no save value to pair with: these stay as they were, and no view shows them
    assert status(table, "operation", "state") == "unconfirmed"
    assert status(table, "land_combat", "phase") == "unconfirmed"
    assert status(table, "land_combat", "progress") == "unknown"


def test_574_fewer_than_three_distinct_values_is_a_candidate_until_a_second_round():
    table, mem, _made = calibrated(rounds=1)
    assert status(table, "country", "operations") == "candidate"        # two countries run operations
    assert status(table, "unit", "owner") == "candidate"                # divisions of two countries
    assert status(table, "timed_decision", "state") == "candidate"      # every mission is active: all 0
    assert table.klass("unit")["instances"]["status"] == "candidate"    # one scan without a stray object
    assert sight(mem, table).view("operations", "GER")["ok"] is False
    assert sight(mem, table).view("supply", "GER")["ok"] is False
    with pytest.raises(memcal.CalibrationError, match="already used for a round"):
        memcal.run_round(mem, table, H.save_text(), today="t")
    table, mem, _made = calibrated(rounds=2)                            # an earlier moment as well
    assert status(table, "country", "operations") == "confirmed"        # four countries by now
    assert status(table, "unit", "owner") == "confirmed"
    assert table.klass("unit")["instances"]["status"] == "confirmed"    # and a division died between
    assert status(table, "timed_decision", "state") == "candidate"      # zeros prove nothing, ever
    assert sight(mem, table).view("supply", "GER")["ok"] is True


def test_574_negative_control_the_same_moment_under_new_save_dates_confirms_nothing_more():
    table, mem, _made = calibrated(rounds=1)
    for n in range(3):                                   # the game did not move; only the date did
        memcal.run_round(mem, table, H.save_text(date=f"1941.9.{n + 1}.1"), today="t", unit_tags=UNITS)
    assert status(table, "country", "operations") == "candidate"
    assert status(table, "unit", "owner") == "candidate"
    assert table.field("unit", "owner")["evidence"]["distinct"] == 2
    assert table.klass("unit")["instances"]["status"] == "candidate"    # nothing died: no turnover
    assert sight(mem, table).view("supply", "GER")["ok"] is False


def test_574_negative_control_a_coincidence_is_not_settled_by_repeating_the_round():
    world = {t: {**c, "ops": c["ops"][:1] if t == "GER" else []} for t, c in H.WORLD.items()}
    table = H.committed()
    mem, made = H.build(table, world)
    mem.put(made["ops"]["GER"][0] + 0x20, "<i", 175)     # an unrelated 175 before the real one
    for n in range(3):
        memcal.run_round(mem, table, H.save_text(world, date=f"1941.9.{n + 1}.1"), today="t")
    fd = table.field("operation", "duration_days")
    assert fd["status"] == "candidate" and fd["evidence"]["distinct"] == 1
    assert {"at": [hex(H.OP_DAYS)], "type": "i32"} in [{"at": fd["at"], "type": fd["type"]}, *fd["alts"]]


def test_574_evidence_starts_again_when_the_offset_changes_or_was_refuted():
    table, _mem, _made = calibrated()
    assert table.field("country", "fuel")["evidence"]["distinct"] == 8
    world = copy.deepcopy(H.WORLD)
    for tag, value in (("GER", 1.0), ("SOV", 2.0), ("ENG", 0.0), ("FRA", 0.0)):
        world[tag]["fuel"] = value
    mem, made = H.build(table, world)
    off = H.offsets(table)["fuel"]
    reader = memsight.Reader(mem, table, H.BASE, strict=False)
    for tag, c in world.items():                         # this build keeps fuel 0x40 further on (+0x48)
        at = reader.resolve(made["countries"][tag], off)
        mem.put(at, "<q", 0)
        mem.put(at + 0x40, "<q", H.fx64(c["fuel"]))
        mem.put(at + 0x48, "<q", H.fx64(c["fuel"]))      # and a copy beside it
    memcal.run_round(mem, table, H.save_text(world, date="1941.9.9.1"), today="t")
    fd = table.field("country", "fuel")                  # was confirmed on 8 values at +0x8
    assert fd["status"] == "candidate" and fd["at"] == ["0x1580", "0x48"] and "0x8" in fd["refuted"]
    assert fd["alts"] == [{"at": ["0x1580", "0x50"], "type": "fixed64"}]
    assert (fd["evidence"]["rounds"], fd["evidence"]["distinct"]) == (1, 2)
    assert sight(mem, table).view("top", "GER")["not_confirmed"] == ["fuel"]


def test_574_a_wrong_derived_offset_is_refuted_and_the_right_one_found():
    table = H.committed()
    mem, _made = H.build(table)                          # the game keeps command power at 0x1f0
    table.field("country", "command_power")["at"] = ["0x1e8"]           # the table says otherwise
    table.field("country", "fuel")["at"] = ["0x1580", "0x18"]
    memcal.run_round(mem, table, H.save_text(), today="2026-12-25")
    fd = table.field("country", "command_power")
    assert (fd["status"], fd["at"]) == ("confirmed", ["0x1f0"]) and "0x1e8" in fd["refuted"]
    fd = table.field("country", "fuel")
    assert (fd["status"], fd["at"]) == ("confirmed", ["0x1580", "0x8"]) and "0x18" in fd["refuted"]


def test_574_negative_control_a_value_that_is_nowhere_in_memory_is_refuted_not_confirmed():
    table = H.committed()
    mem, _made = H.build(table)
    world = copy.deepcopy(H.WORLD)
    for tag in world:
        world[tag]["max_fuel"] += 1.0                    # the save disagrees with the game
        world[tag]["convoys"] += 1
    report = memcal.run_round(mem, table, H.save_text(world), today="2026-12-25")
    assert status(table, "country", "fuel_capacity") == "refuted"
    assert status(table, "country", "convoys") == "unknown"
    assert table.field("country", "convoys")["at"] is None
    assert status(table, "country", "fuel") == "confirmed"
    assert sight(mem, table).view("top", "GER")["not_confirmed"] == ["fuel_capacity", "convoys"]
    assert any(r.status == "refuted" and r.name == "fuel_capacity" for r in report.rows)


def test_574_a_second_round_narrows_two_offsets_to_one():
    table = H.committed()
    mem, made = H.build(table)
    for b, (_i, province, _h, _a, _d) in zip(made["battles"], H.BATTLES, strict=True):
        mem.put(b + 0x200, "<i", province)               # a cached copy: fits this round too
    memcal.run_round(mem, table, H.save_text(), today="t")
    fd = table.field("land_combat", "province")
    assert fd["status"] == "candidate" and fd["at"] == [hex(H.LC_PROVINCE)]
    assert fd["alts"] == [{"at": ["0x200"], "type": "i32"}]
    moved = [(i, p + 7, h, a, d) for i, p, h, a, d in H.BATTLES]
    mem2, made2 = H.build(table, battles=moved)
    for b, (_i, province, _h, _a, _d) in zip(made2["battles"], H.BATTLES, strict=True):
        mem2.put(b + 0x200, "<i", province)              # the copy is stale now
    memcal.run_round(mem2, table, H.save_text(battles=moved, date="1941.7.2.1"), today="t")
    fd = table.field("land_combat", "province")
    assert (fd["status"], fd["at"]) == ("confirmed", [hex(H.LC_PROVINCE)]) and "alts" not in fd


def test_574_a_stray_object_keeps_a_scanned_list_out():
    table = H.committed()
    world, battles = H.earlier()
    for n, (w, b) in enumerate(((world, battles), (None, None))):
        mem, _made = H.build(table, w, b)
        ghost = mem.alloc(0x400)                         # a division that died: freed, bytes intact
        mem.put(ghost, "<Q", H.BASE + table.vtable_rva("unit"))
        mem.put(ghost + H.UNIT_ID, "<i", 999)
        memcal.run_round(mem, table, H.save_text(w, b, date=f"1941.8.{n + 1}.1"), today="t", unit_tags=UNITS)
    assert table.klass("unit")["instances"]["status"] == "refuted"
    assert status(table, "unit", "owner") == status(table, "unit", "supply_ratio") == "confirmed"
    got = sight(mem, table).view("supply", "GER")
    assert got["ok"] is False and "how to list division supply in memory is not confirmed" in got["why"]


def test_574_an_owner_that_cannot_be_read_fails_the_view_instead_of_hiding_the_division():
    table, mem, made = calibrated()
    ms = sight(mem, table)
    assert [r["id"] for r in ms.view("supply", "GER")["rows"]] == [16, 17, 18]
    mem.put(made["units"][0] + H.UNIT_OWNER, "<i", 4000)              # no such tag index
    got = ms.view("supply", "GER")
    assert got["ok"] is False and "could not be read" in got["why"]
    table.field("country", "tag_text")["status"] = "candidate"        # and with no way to find GER
    other = memsight.MemSight(mem, table, threaded=False, playset="another playset")
    assert other.view("supply", "GER") == {"ok": False, "not_confirmed": [],
                                           "why": "GER was not found in the game's country table"}


def test_574_a_short_read_does_not_hide_the_rest_of_the_region_and_a_failed_scan_is_retried():
    table, mem, made = calibrated()
    vt = H.BASE + table.vtable_rva("unit")
    whole = memsight.scan_instances(mem, {vt: "unit"})["unit"]
    assert whole == made["units"]
    gap = (made["units"][0] - H.HEAP) // 0x1000 * 0x1000 - 0x2000    # a page given back, before them

    class Holey:
        regions = mem.regions

        @staticmethod
        def read(address, size):
            data = mem.read(address, size)
            cut = H.HEAP + gap - address
            return data[:cut] if 0 <= cut < len(data) else data

    assert memsight.scan_instances(Holey, {vt: "unit"})["unit"] == whole
    ms = sight(mem, table)
    assert ms.view("supply", "GER")["ok"]
    fail = {"on": True}
    real = ms.mem.regions

    def regions():
        if fail["on"]:
            raise OSError("the process is busy")
        return real()

    ms.mem.regions, ms.scanned_at = regions, None
    ms._rescan()
    got = ms.view("supply", "GER")
    assert got["ok"] is False and "the memory scan failed (OSError: the process is busy)" in got["why"]
    fail["on"] = False
    assert "another has started" in ms.view("supply", "GER")["why"]   # that look started the next pass
    assert ms.view("supply", "GER")["ok"] is True


def test_574_a_scanned_list_too_old_is_not_shown():
    table, mem, _made = calibrated()
    now = {"t": 1000.0}
    ms = memsight.MemSight(mem, table, threaded=False, playset=PLAYSET, clock=lambda: now["t"])
    assert ms.view("supply", "GER")["listed_at"] == 1000.0
    now["t"] += memsight.STALE_S + 1
    got = ms.view("supply", "GER")                       # unthreaded: the new scan is done at once
    assert got["ok"] and got["listed_at"] == now["t"] and ms.scans == 2
    ms.threaded, ms._rescan = True, lambda: None         # a scan that has not come back yet
    now["t"] += memsight.STALE_S + 1
    got = ms.view("supply", "GER")
    assert got["ok"] is False and "s old; a new scan has started" in got["why"]


def test_574_the_first_country_may_have_index_zero():
    table = H.committed()
    mem, _made = H.build(table, index_base=0)
    memcal.run_round(mem, table, H.save_text(), today="t")
    assert table.field("game_state", "countries")["index_base"] == 0
    assert status(table, "country", "political_power") == "confirmed"
    assert status(table, "operation", "target") == "confirmed"
    assert sight(mem, table).view("top", "SOV")["rows"][0]["political_power"] == pytest.approx(9.76942)


def test_574_the_round_refuses_a_running_game():
    table = H.committed()
    mem, made = H.build(table)

    def tick():                                           # a day passes between the two reads
        reader = memsight.Reader(mem, table, H.BASE, strict=False)
        path = memsight.path_of(table.field("country", "political_power"))
        at = reader.resolve(made["countries"]["GER"], path)
        mem.put(at, "<q", H.fx64(124.0))

    with pytest.raises(memcal.CalibrationError, match="not paused"):
        memcal.run_round(mem, table, H.save_text(), today="t", wait=tick)
    assert not table.any_confirmed()
    memcal.run_round(mem, table, H.save_text(date="1941.6.23.1"), today="t", wait=lambda: None)


def test_574_the_outcome_is_written_and_read_back(tmp_path, monkeypatch):
    table, mem, _made = calibrated()
    path = table.save(tmp_path / "mem_offsets.json")
    monkeypatch.setenv(memsight.ENV_TABLE, str(path))
    again = memsight.Table.load()
    assert again.doc == table.doc and again.any_confirmed()
    ms = memsight.MemSight(mem, threaded=False, playset=PLAYSET)        # the table the env names
    assert ms.view("top", "GER")["rows"][0]["command_power"] == pytest.approx(31.39279)
    assert memsight.MemSight(mem, again, threaded=False, playset="another playset").view("top", "GER")["ok"]


def test_574_without_the_tag_text_the_stored_order_serves_the_same_playset_only():
    table, mem, _made = calibrated()
    table.field("country", "tag_text")["status"] = "candidate"
    assert sight(mem, table).view("top", "SOV")["rows"][0]["political_power"] == pytest.approx(9.76942)
    other = memsight.MemSight(mem, table, threaded=False, playset=memsight.playset_key(["GER", "XXX"]))
    assert other.view("top", "SOV") == {"ok": False, "not_confirmed": [],
                                        "why": "SOV was not found in the game's country table"}


def test_574_rebase_moves_the_table_to_another_build_and_unconfirms_everything(monkeypatch):
    table, mem, _made = calibrated()

    class Image:
        timestamp = H.STAMP + 5

    moved = {kl["rtti"]: memsight.hexint(kl["vtable_rva"]) + 0x40 for kl in table.classes.values()}
    monkeypatch.setattr(memcal.cmdmap, "read_image", lambda data: Image)
    monkeypatch.setattr(memcal, "vtables_of", lambda exe, names: {n: moved[n] for n in names})
    lacking = memsight.Table(copy.deepcopy(table.doc))                # a class the new build lacks
    moved[table.klass("decision")["rtti"]] = None
    notes = memcal.rebase(lacking, b"exe", today="2026-12-26")
    assert lacking.vtable_rva("decision") is None and any("CDecision" in n for n in notes)
    moved[table.klass("decision")["rtti"]] = table.vtable_rva("decision") + 0x40
    was = table.vtable_rva("country")
    memcal.rebase(table, b"exe", today="2026-12-26")
    assert table.timestamp == H.STAMP + 5 and table.vtable_rva("country") == was + 0x40
    assert not table.any_confirmed() and "tag_order" not in table.doc["image"]
    fd = table.field("country", "political_power")
    assert (fd["status"], fd["confidence"], fd["at"]) == ("unconfirmed", "low", ["0xf90", "0xe0"])
    assert "evidence" not in fd and fd["derived"].startswith("carried over from the build")
    assert table.root("game_state")["status"] == "unconfirmed"
    assert table.klass("land_combat")["instances"] == {"status": "unknown", "route": None}
    assert sight(mem, table).view("top", "GER")["ok"] is False
    new, _ = H.build(table, stamp=H.STAMP + 5)                        # the updated game, same layout
    memcal.run_round(new, table, H.save_text(date="1942.1.1.1"), today="2026-12-26")
    assert status(table, "country", "political_power") == "confirmed"
    assert sight(new, table).view("top", "GER")["ok"] is True


def test_574_a_table_written_while_the_session_runs_is_taken_up(tmp_path, monkeypatch):
    rig = tmp_path / "rig_offsets.json"
    monkeypatch.setenv(memsight.ENV_TABLE, str(rig))                  # named before it exists
    table, mem, _made = calibrated()
    ms = memsight.MemSight(mem, threaded=False, playset=PLAYSET)
    assert ms.view("top", "GER")["ok"] is False and ms.state == "unconfirmed"
    table.save(rig)                                                   # the calibration writes it
    assert ms.view("top", "GER")["rows"][0]["political_power"] == pytest.approx(123.45678)


# --- (7) the docs -------------------------------------------------------------------------------


def test_574_the_doc_has_the_status_table_of_the_data_file_and_the_rehearsal_steps():
    doc = DOC.read_text(encoding="utf-8")
    assert memsight.status_markdown() in doc, \
        "docs/live-sight.md's memory table is out of date: paste memsight.status_markdown()"
    assert "designed, not built" not in doc
    rehearsal = (ROOT / "docs" / "rehearsal10.md").read_text(encoding="utf-8")
    assert "scripts/memcal.py" in rehearsal and "#574" in rehearsal
