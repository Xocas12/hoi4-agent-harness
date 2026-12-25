"""#528: the unit and order commands' layouts, and the recipe that carries them (v3: up to twelve
constructor arguments, and array appends in factory mode). What is checked here is the marshalling
and the DLL's own handling of it; whether the engine takes each command is the rig's to show."""

import copy
import hashlib
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from hoi4_harness import cmdchannel, cmdmap
from hoi4_harness.cmdchannel import Recipe

ROOT = Path(__file__).resolve().parents[1]
EXE = Path(os.environ.get("HOI4_EXE", "C:/Program Files (x86)/Steam/steamapps/common/"
                                      "Hearts of Iron IV/hoi4.exe"))
UNIT = {"unit_type": 51, "unit_id": 256}
#: Every layout #528 adds, with values to build it from (ids as a text save writes them).
BUILDS = {
    "CStrategicRedeploymentCommand": {**UNIT, "province": 2493},
    "CMoveCommand": {**UNIT, "province": 2493},
    "CSupportAttackCommand": {**UNIT, "province": 2493},
    "CCancelMovementCommand": {**UNIT},
    "COrderUnassignCommand": {**UNIT, "order_type": 1, "order_id": 3590},
    "COrderExecuteCommand": {"order_type": 1, "order_id": 3590},
    "CSetOrderGroupExecutionTypeCommand": {"group_type": 53, "group_id": 42, "execution": 2},
    "COrderGroupCommand": {"theatre_type": 67, "theatre_id": 42, "unit_type": [51, 4713],
                           "unit_id": [256, 133371]},
    "COrderAssignCommand": {**UNIT, "order_type": 1, "order_id": 3590},
    "CMassMoveCommand": {"province": [11, 12, 13], "unit_type": [51], "unit_id": [256]},
}


#: The ones that need the v3 DLL; the rest fit v2 and the DLL already in the rig.
V3 = {"CMoveCommand", "COrderGroupCommand", "COrderAssignCommand", "CMassMoveCommand"}
#: What the rig said of each (2026-12-25): posted and read back, or not posted. The one that
#: crashed the game is static again, behind the class tests (#537, #542).
RIG = {"CStrategicRedeploymentCommand": "confirmed", "CMoveCommand": "confirmed"}
CRASHED = "COrderGroupCommand"


def _as_read():
    """The layouts as the disassembly gave them, before the rig: every #528 entry ``static``. The
    marshalling tests build from these, so the bytes stay pinned whatever the rig says later."""
    lay = copy.deepcopy(cmdchannel.load_layouts())
    for name in BUILDS:
        lay["commands"][name]["status"] = "static"
        lay["commands"][name].pop("needs", None)     # as read: before the class-test guard (#537)
    return lay


STATIC = _as_read()


def _group_recipe(**values):
    return cmdchannel.recipe_for("COrderGroupCommand", layouts=STATIC, allow_static=True, **values)


class _Transport:
    def __init__(self, version=None):
        self.sent = []
        if version is not None:
            self.recipe_version = lambda: version

    def inject(self, dll): ...

    def signatures_matched(self):
        return True

    def send(self, message):
        self.sent.append(message)

    def acks(self):
        return []


def test_528_a_v3_recipe_is_not_sent_to_a_dll_that_reads_only_v2(tmp_path):
    """A DLL built before v3 reads 128 bytes; a 256-byte message ends its pipe session with no
    ack. So v3 goes out only when the DLL logged that it takes it."""
    move = cmdchannel.recipe_for("CMoveCommand", allow_static=True, **UNIT, province=1)
    redeploy = cmdchannel.recipe_for("CStrategicRedeploymentCommand", allow_static=True, **UNIT, province=1)
    for transport in (_Transport(), _Transport(2)):
        ch = cmdchannel.CommandChannel(transport, Path("x.dll"))
        ch.open()
        with pytest.raises(cmdchannel.NotReady, match="needs v3"):
            ch.post(move)
        assert transport.sent == [] and ch.post(redeploy) == 1 and len(transport.sent) == 1
    new = _Transport(3)
    ch = cmdchannel.CommandChannel(new, Path("x.dll"))
    ch.open()
    assert ch.post(move) == 1 and len(new.sent[0]) == 256
    # the log: only this game's line counts
    log = tmp_path / "llmb_cmd.log"
    log.write_text("llmb_cmd recipe v3 (pid 11)\nllmb_cmd ready: signatures matched, pipe llmb-cmd-11\n")
    assert cmdchannel.DllLog(log, 12).recipe_version() == 2
    seen = cmdchannel.DllLog(log, 11)
    seen.start = 0
    assert seen.recipe_version() == 3 and seen.signatures_matched() is True


def test_528_a_blob_argument_must_leave_room_for_a_unit_in_v3():
    wide = (1, 2, 3, 4)
    Recipe(1, 0x40, (cmdchannel.Blob(88), *wide), bytes(120)).pack()
    with pytest.raises(ValueError, match="outside"):
        Recipe(1, 0x40, (cmdchannel.Blob(89), *wide), bytes(120)).pack()


def _entries(message: bytes) -> list[tuple[int, int, int]]:
    blob = message[136:256]
    return [e for e in (struct.unpack_from("<HBxI", blob, 8 * i) for i in range(15)) if e[1]]


def test_528_every_new_layout_builds_a_recipe_from_save_handles():
    lay = cmdchannel.load_layouts()
    for name, values in BUILDS.items():
        assert lay["commands"][name]["status"] == RIG.get(name, "static"), name
        r = cmdchannel.recipe_for(name, layouts=STATIC, allow_static=True, **values)
        assert r.wire == (3 if name in V3 else 2) and len(r.pack(1)) == (256 if name in V3 else 128), name
        with pytest.raises(ValueError, match="not confirmed"):       # negative: static is refused
            cmdchannel.recipe_for(name, layouts=STATIC, **values)
        if RIG.get(name) == "confirmed":                             # the rig's word: no flag needed
            assert cmdchannel.recipe_for(name, **values).pack(1) == r.pack(1), name
        elif name not in RIG:
            with pytest.raises(ValueError, match="not confirmed"):
                cmdchannel.recipe_for(name, **values)


def test_528_a_layout_that_crashed_the_game_is_refused_whoever_asks():
    """COrderGroupCommand took the rig's game down (access violation inside its own validity
    check, called with the class tests off). The cause is read (#537) and the DLL validates
    through the engine's wrapper (#542), so the entry is static again, and ``--allow-static``
    alone still builds nothing: it needs the DLL's word that the class tests are on. A layout
    marked unsafe is refused whatever is passed."""
    values = BUILDS[CRASHED]
    entry = cmdchannel.load_layouts()["commands"][CRASHED]
    assert entry["status"] == "static" and entry["needs"] == "class_tests"
    with pytest.raises(ValueError, match="not confirmed"):
        cmdchannel.recipe_for(CRASHED, **values)
    with pytest.raises(ValueError, match="only posted with the engine's class tests on"):
        cmdchannel.recipe_for(CRASHED, allow_static=True, **values)
    assert not cmdchannel.confirmed(CRASHED)
    unsafe = copy.deepcopy(cmdchannel.load_layouts())
    unsafe["commands"][CRASHED]["status"] = "unsafe"
    for allow in (False, True):
        with pytest.raises(ValueError, match="unsafe: posting it crashed the game"):
            cmdchannel.recipe_for(CRASHED, layouts=unsafe, allow_static=allow, class_tests=True,
                                  **values)
    # negative: the same values build as read, so it is the status and the need that refuse
    assert _group_recipe(**values).wire == 3
    for name in (*RIG, CRASHED):                             # the rig's word carries the session it came from
        evidence = cmdchannel.load_layouts()["commands"][name]["evidence"]
        assert "2026-12-25" in evidence and "pid 25476" in evidence, name
    typo = copy.deepcopy(STATIC)                 # a status nobody defined opens for no flag either
    typo["commands"]["COrderGroupCommand"]["status"] = "Unsafe"
    with pytest.raises(ValueError, match="not confirmed"):
        cmdchannel.recipe_for("COrderGroupCommand", layouts=typo, allow_static=True, **values)


def test_528_a_unit_is_a_blob_with_its_type_and_id_at_0x18():
    """The unit commands read the division's {type, id} at +0x18 of the object they are handed:
    the save's ``id={ id=256 type=51 }`` with the type first."""
    r = cmdchannel.recipe_for("CStrategicRedeploymentCommand", allow_static=True, **UNIT, province=2493)
    assert r.wire == 2 and r.args == (cmdchannel.Blob(0), 2493, 1, 2)
    assert struct.unpack_from("<II", r.blob, 0x18) == (51, 256) and r.blob[:0x18] == bytes(0x18)


def test_528_a_recipe_that_fits_v2_is_still_sent_as_v2():
    """The DLL in the rig was built before v3: everything it could take must reach it unchanged."""
    lay = cmdchannel.load_layouts()
    for name, cmd in lay["commands"].items():
        if cmd["status"] != "confirmed" or name in V3:
            continue
        values = {f: 1 for a in cmd["args"] if a["kind"] == "blob" for f in a["fields"]}
        values |= {a["name"]: 1 for a in cmd["args"] if a["kind"] == "imm"}
        values |= {f["name"]: 1 for f in cmd.get("fields", ()) if "name" in f}   # factory mode (#481)
        message = cmdchannel.recipe_for(name, **values).pack(9)
        assert len(message) == 128 and message[:4] == b"LLM2", name
    r = Recipe(0x1000, 0x40, (1, 2, 3, 4), bytes(64))
    assert r.wire == 2 and len(r.pack()) == cmdchannel.RECIPE_BYTES
    # the bytes origin/main (655e830) sent for the confirmed commands and a factory recipe
    sent = [cmdchannel.recipe_for("CPauseGame").pack(3),
            cmdchannel.recipe_for("CRemoveProductionLineCommand", line_type=56, line_id=141).pack(4),
            cmdchannel.recipe_for("CSetProductionLineAmountToProduceCommand", line_type=56,
                                  line_id=141, amount=500).pack(5),
            Recipe.from_factory(0xA5C350, 0xF0, {0x28: (4, 2), 0x34: (4, 1234)}).pack(6)]
    assert hashlib.sha256(b"".join(sent)).hexdigest() == (
        "8b097baf76e0c5422c52e701536bb29a318239dea9bc2841745f3dc240813060")


def test_528_nine_arguments_go_as_v3_in_order():
    r = cmdchannel.recipe_for("CMoveCommand", allow_static=True, **UNIT, province=2493, flag_84=1)
    assert r.wire == 3 and len(r.args) == 9
    m = r.pack(seq=5)
    magic, seq, ctor, size, argc, flags = struct.unpack_from("<6I", m, 0)
    assert (magic, seq, ctor, size, argc, flags) == (cmdchannel.RECIPE3_MAGIC, 5, 0x13FF3A0, 136, 9, 0)
    assert list(m[24:33]) == [cmdchannel.ARG_BLOB] + [cmdchannel.ARG_IMM] * 8 and m[33:36] == bytes(3)
    assert struct.unpack_from("<12Q", m, 40) == (0, 2493, 1, 2, 1, 0, 0, 0, 0, 0, 0, 0)
    assert struct.unpack_from("<II", m, 136 + 0x18) == (51, 256)
    # the defaults are the AI's own call: replace, kind 2, every flag off
    assert cmdchannel.recipe_for("CMoveCommand", allow_static=True, **UNIT,
                                 province=1).args[2:] == (1, 2, 0, 0, 0, 0, 0)


def test_528_negative_a_missing_value_names_itself():
    with pytest.raises(ValueError, match="province"):
        cmdchannel.recipe_for("CMoveCommand", allow_static=True, **UNIT)
    with pytest.raises(ValueError, match="unit_type"):
        cmdchannel.recipe_for("CMoveCommand", allow_static=True, unit_id=1, province=1)
    with pytest.raises(ValueError, match="theatre_id"):
        _group_recipe(theatre_type=67, **UNIT)


def test_528_factory_appends_carry_handles_and_provinces():
    r = _group_recipe(**BUILDS["COrderGroupCommand"])
    assert r.wire == 3 and r.flags == cmdchannel.FLAG_FACTORY and r.ctor_rva == 0x18D8430
    assert _entries(r.pack(1)) == [
        (0x28, 1, 0), (0x48, 4, 67), (0x4C, 4, 42),
        (0x30, cmdchannel.OP_APPEND8, 51), (0x30, cmdchannel.OP_HIGH, 256),
        (0x30, cmdchannel.OP_APPEND8, 4713), (0x30, cmdchannel.OP_HIGH, 133371)]
    path = cmdchannel.recipe_for("CMassMoveCommand", allow_static=True, **BUILDS["CMassMoveCommand"])
    assert [e for e in _entries(path.pack(1)) if e[0] == 0x28] == [
        (0x28, cmdchannel.OP_APPEND4, p) for p in (11, 12, 13)]


def test_528_negative_appends_are_bounded():
    with pytest.raises(ValueError, match="outside"):               # the header would overrun
        Recipe.from_factory(1, 0x40, {}, appends=((0x30, 8, 1),))
    with pytest.raises(ValueError, match="outside"):               # the CCommand base
        Recipe.from_factory(1, 0x60, {}, appends=((0x10, 8, 1),))
    with pytest.raises(ValueError, match="outside"):               # not an element width
        Recipe.from_factory(1, 0x60, {}, appends=((0x30, 2, 1),))
    with pytest.raises(ValueError, match="at most"):               # eight handles are 16 entries
        Recipe.from_factory(1, 0x60, {}, appends=tuple((0x30, 8, i) for i in range(8)))
    with pytest.raises(ValueError, match="same number"):
        _group_recipe(theatre_type=67, theatre_id=42,
                      unit_type=[51, 51], unit_id=[1])


def test_528_layouts_match_the_installed_executable():
    """Each layout's constructor and factory build that class, and its size is what the class's
    factory allocates. Skipped where the game is not installed (CI)."""
    if not EXE.is_file():
        pytest.skip("hoi4.exe is not installed here")
    data = EXE.read_bytes()
    lay = cmdchannel.load_layouts()
    if cmdmap.read_image(data).timestamp != lay["image"]["pe_timestamp"]:
        pytest.skip("the installed game is another build than the layouts")
    assert cmdmap.check_layouts(data, lay) == []
    # negative controls: a wrong size, another class's constructor, a constructor given as factory
    bad = copy.deepcopy(lay)
    bad["commands"]["CMoveCommand"]["size"] = 128
    bad["commands"]["CSupportAttackCommand"]["ctor_rva"] = "0x13ff3a0"
    bad["commands"]["COrderGroupCommand"]["factory_rva"] = "0x18d1260"
    problems = cmdmap.check_layouts(data, bad)
    assert len(problems) == 3
    for name in ("CMoveCommand: size 128", "CSupportAttackCommand: ctor_rva",
                 "COrderGroupCommand: factory_rva"):
        assert any(p.startswith(name) for p in problems), problems


def test_528_negative_layouts_for_another_build_are_reported():
    from cmdmap_helpers import build

    data = build({"CPauseGame": ("ai",)})
    lay = cmdchannel.load_layouts()
    assert cmdmap.check_layouts(data, lay) == [
        f"the layouts are for PE timestamp {lay['image']['pe_timestamp']}, the image has "
        f"{cmdmap.read_image(data).timestamp}"]


def _cc() -> str | None:
    for cand in (os.environ.get("LLMB_CC"), "clang"):
        if cand and shutil.which(cand):
            return shutil.which(cand)
    return None


@pytest.mark.skipif(sys.platform != "win32", reason="the DLL is a Windows build")
def test_528_the_dll_decodes_both_recipes_and_appends_through_the_arrays_allocator(tmp_path):
    """The DLL's own decode, field writes and array appends, compiled into a small program and run
    against recipes cmdchannel packed (no game). Skipped without the toolchain (LLMB_CC or clang)."""
    cc = _cc()
    if cc is None:
        pytest.skip("no C compiler (set LLMB_CC to the llvm-mingw clang)")
    (tmp_path / "signatures.h").write_text(
        "#define LLMB_PE_TIMESTAMP 1u\n#define LLMB_SESSION_POST_RVA 0x1000u\n"
        "static const unsigned char LLMB_SESSION_POST_SIG[] = {0};\n"
        "#define LLMB_OPERATOR_NEW_RVA 0x1000u\nstatic const unsigned char LLMB_OPERATOR_NEW_SIG[] = {0};\n"
        "#define LLMB_LOCAL_USER_RVA 0x1000u\nstatic const unsigned char LLMB_LOCAL_USER_SIG[] = {0};\n"
        "#define LLMB_GAME_GLOBAL_RVA 0x1000u\n#define LLMB_SINK_SINGLETON_RVA 0x1000u\n"
        "#define LLMB_SINK_VTABLE_OFFSET 0x88u\n#define LLMB_VALID_VTABLE_OFFSET 0x48u\n"
        "#define LLMB_INGAME_IDLER_VTABLE_RVA 0x1000u\n", encoding="utf-8")
    v2 = cmdchannel.recipe_for("CStrategicRedeploymentCommand", allow_static=True, **UNIT, province=2493)
    v3 = cmdchannel.recipe_for("CMoveCommand", allow_static=True, **UNIT, province=2493)
    fac = _group_recipe(**BUILDS["COrderGroupCommand"])
    path = Recipe.from_factory(0x2000, 0x60, {0x58: (4, 3)},
                               appends=tuple((0x28, 4, 100 + i) for i in range(9)))
    old = Recipe.from_factory(0x2000, 0x60, {0x58: (4, 3)})        # v2 factory: writes only
    for name, recipe in (("v2", v2), ("v3", v3), ("fac", fac), ("path", path), ("old", old)):
        (tmp_path / f"{name}.bin").write_bytes(recipe.pack(7))
    # negative inputs: a v2 message relabelled v3, a truncated message, an append in a v2 message
    (tmp_path / "relabel.bin").write_bytes(b"LLM3" + v2.pack(7)[4:])
    (tmp_path / "short.bin").write_bytes(v3.pack(7)[:200])
    smuggled = bytearray(old.pack(7))
    smuggled[64:72] = struct.pack("<HBxI", 0x28, cmdchannel.OP_APPEND4, 5)
    (tmp_path / "smuggled.bin").write_bytes(bytes(smuggled))
    exe = tmp_path / "t.exe"
    build = subprocess.run(
        [cc, "--target=x86_64-w64-windows-gnu", "-O1", "-I", str(tmp_path),
         str(ROOT / "tests" / "data" / "llmb_cmd_unit.c"), "-o", str(exe),
         "-I", str(ROOT / "mod" / "command_dll"), "-static-libgcc", "-lkernel32", "-luser32",
         "-ld3d11", "-ldxgi"], capture_output=True, text=True)
    assert build.returncode == 0, build.stderr
    run = subprocess.run([str(exe), str(tmp_path)], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stdout + run.stderr
    assert run.stdout.strip() == "ok 26", run.stdout      # every CHECK ran
