"""#537: COrderGroupCommand crashed the rig's game inside its own validity check. Read offline, the
handle at +0x48 is a theatre's, not an army's. The corrected layout is pinned here; the entry is
``static`` and needs the engine's class tests (#542) until the rig test in the issue has passed
(tests/test_537_order_group_guarded.py has the builder and the DLL's side)."""

import copy
import os
import struct
from pathlib import Path

import pytest

from hoi4_harness import cmdchannel, cmdmap

EXE = Path(os.environ.get("HOI4_EXE", "C:/Program Files (x86)/Steam/steamapps/common/"
                                      "Hearts of Iron IV/hoi4.exe"))
VALUES = {"theatre_type": 67, "theatre_id": 1, "unit_type": [51], "unit_id": [276]}


def _entries(message: bytes) -> list[tuple[int, int, int]]:
    blob = message[136:256]
    return [e for e in (struct.unpack_from("<HBxI", blob, 8 * i) for i in range(15)) if e[1]]


def test_537_the_handle_at_0x48_is_the_theatres_and_the_layout_is_not_confirmed():
    lay = cmdchannel.load_layouts()
    cmd = lay["commands"]["COrderGroupCommand"]
    assert cmd["status"] == "static" and cmd["needs"] == "class_tests"
    assert [(f["name"], f["offset"]) for f in cmd["fields"]] == [
        ("mode", "0x28"), ("theatre_type", "0x48"), ("theatre_id", "0x4c")]
    assert "CTheatre" in cmd["evidence"] and "NEW army" in cmd["effect"]
    assert cmd["effect"].startswith("as read from the executable")   # posted once in rehearsal 10 (#690)
    # the guard that let the army through was the DLL's raw call, and an AI country skips the unit tests
    assert "0x22e2ef0" in cmd["evidence"] and "0x749210" in cmd["evidence"]
    with pytest.raises(ValueError, match="not confirmed"):       # proposed, not confirmed
        cmdchannel.recipe_for("COrderGroupCommand", class_tests=True, **VALUES)
    with pytest.raises(ValueError, match="class tests on"):      # and never without the guard
        cmdchannel.recipe_for("COrderGroupCommand", allow_static=True, **VALUES)
    static = copy.deepcopy(lay)
    r = cmdchannel.recipe_for("COrderGroupCommand", layouts=static, allow_static=True,
                              class_tests=True, **VALUES)
    assert r.flags == cmdchannel.FLAG_FACTORY | cmdchannel.FLAG_CLASS_TESTS and r.wire == 4
    assert r.ctor_rva == 0x18D8430
    assert _entries(r.pack(1)) == [
        (0x28, 1, 0), (0x48, 4, 67), (0x4C, 4, 1),
        (0x30, cmdchannel.OP_APPEND8, 51), (0x30, cmdchannel.OP_HIGH, 276)]
    # negative: the army's handle of the crash is no longer a name this layout takes
    with pytest.raises(ValueError, match="needs theatre_type"):
        cmdchannel.recipe_for("COrderGroupCommand", layouts=static, allow_static=True,
                              class_tests=True, group_type=53, group_id=15318, unit_type=[51],
                              unit_id=[276])


def _cast_target(img, data: bytes, rva: int, length: int = 0x90) -> list[str]:
    """RTTI names a typed-handle checker passes to the dynamic cast as its target (lea r9, [rip+d])."""
    off = img.off(rva)
    code = data[off:off + length]
    out, pos = [], 0
    while (pos := code.find(b"\x4c\x8d\x0d", pos)) >= 0:
        target = rva + pos + 7 + struct.unpack_from("<i", code, pos + 3)[0]
        toff = img.off(target)
        if toff is not None:
            out.append(data[toff + 16:toff + 80].split(b"\0")[0].decode("ascii", "replace"))
        pos += 1
    return out


def test_537_the_executable_casts_the_three_handles_to_theatre_group_and_army_group():
    """The validity check's three typed checkers, read off the installed executable: +0x48 is cast
    to CTheatre, +0x50 to CTheaterGroup, +0x58 to CArmyGroup. Negative: none of them names the
    army's class (COrdersGroup), which is what the crashing post put at +0x48."""
    if not EXE.is_file():
        pytest.skip("no hoi4.exe here")
    data = EXE.read_bytes()
    img = cmdmap.read_image(data)
    if img.timestamp != cmdchannel.load_layouts()["image"]["pe_timestamp"]:
        pytest.skip("the layouts are for another build of the game")
    got = {rva: _cast_target(img, data, rva) for rva in (0x10F7270, 0x18E61D0, 0x10F7150)}
    assert got == {0x10F7270: [".?AVCTheatre@@"], 0x18E61D0: [".?AVCTheaterGroup@@"],
                   0x10F7150: [".?AVCArmyGroup@@"]}
    assert _cast_target(img, data, 0xBBEFE0) == [".?AVCOrdersGroup@@"]   # the army's checker, for contrast
