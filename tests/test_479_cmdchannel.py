"""#479: the command channel marshals a recipe and gates every post on the DLL reporting that its
signatures matched the running image; a stale DLL posts nothing."""

import copy
import struct
from pathlib import Path

import pytest

from hoi4_harness import cmdchannel
from hoi4_harness.cmdchannel import USER, Blob, CommandChannel, NotReady, Recipe


class FakeTransport:
    def __init__(self, matched):
        self._matched = matched
        self.injected = False
        self.sent: list[bytes] = []
        self._acks: list[str] = []

    def inject(self, dll):
        self.injected = True

    def signatures_matched(self):
        return self._matched

    def send(self, message):
        self.sent.append(message)
        seq, ctor = struct.unpack_from("<II", message, 4)
        self._acks.append(f"LLMB|v5|dll|ack|seq={seq}|ctor=0x{ctor:x}|posted=1")

    def acks(self):
        out, self._acks = self._acks, []
        return out


def test_479_recipe_packs_to_the_dll_struct_size_and_layout():
    blob = Recipe(ctor_rva=0x11d37d0, size=64, args=(5, 7)).pack(seq=9)
    assert len(blob) == cmdchannel.RECIPE_BYTES == 128
    magic, seq, ctor, size, argc, flags = struct.unpack_from("<6I", blob, 0)
    assert (magic, seq, ctor, size, argc, flags) == (cmdchannel.RECIPE_MAGIC, 9, 0x11d37d0, 64, 2, 0)
    assert struct.unpack_from("<4B", blob, 24) == (0, 0, 0, 0)
    assert struct.unpack_from("<4Q", blob, 32) == (5, 7, 0, 0)


def test_479_user_and_blob_arguments_are_marked_by_kind():
    """The sender's name and a by-reference struct are not values the caller can pass: the recipe
    marks them (kind 1 = the local user's name, kind 2 = a pointer into the blob) for the DLL."""
    line = struct.pack("<QII", 0, 42, 7)
    blob = Recipe(0x11d6770, 0x30, (Blob(0), USER, -1), blob=line, flags=1).pack()
    assert struct.unpack_from("<I", blob, 20)[0] == 1
    assert struct.unpack_from("<4B", blob, 24) == (2, 1, 0, 0)
    assert struct.unpack_from("<4Q", blob, 32) == (0, 0, 0xFFFFFFFFFFFFFFFF, 0)
    assert blob[64:64 + len(line)] == line and len(blob) == 128


def test_479_negative_bad_arguments_are_refused():
    with pytest.raises(ValueError):
        Recipe(1, 8, (Blob(49),)).pack()       # a 16-byte struct must fit in the blob
    with pytest.raises(ValueError):
        Recipe(1, 8, blob=bytes(121)).pack()    # past recipe v3's blob too (#528)
    with pytest.raises(TypeError):
        Recipe(1, 8, ("GER",)).pack()


def test_479_more_than_twelve_args_is_refused():
    """Four fit recipe v2; five to twelve go as v3 (#528, tests/test_528_unit_commands.py)."""
    with pytest.raises(ValueError):
        Recipe(ctor_rva=1, size=8, args=tuple(range(13))).pack()


def test_479_post_sends_when_the_dll_signatures_matched():
    t = FakeTransport(matched=True)
    ch = CommandChannel(transport=t, dll=Path("llmb_cmd.dll"))
    ch.open()
    assert ch.ready() and ch.post(Recipe(0x11d37d0, 64, (5,))) == 1
    assert ch.post(Recipe(0x11d37d0, 64, (6,))) == 2
    assert len(t.sent) == 2 and ch.deliver() == ["LLMB|v5|dll|ack|seq=1|ctor=0x11d37d0|posted=1",
                                                 "LLMB|v5|dll|ack|seq=2|ctor=0x11d37d0|posted=1"]


def test_479_negative_stale_dll_posts_nothing():
    """The DLL reports its signatures did not match (a stale build against a patched game): the
    channel refuses to post and sends nothing, so the caller falls back to the mod route."""
    t = FakeTransport(matched=False)
    ch = CommandChannel(transport=t, dll=Path("llmb_cmd.dll"))
    ch.open()
    assert not ch.ready()
    with pytest.raises(NotReady):
        ch.post(Recipe(0x11d37d0, 64, (5,)))
    assert t.sent == []


def test_479_negative_not_injected_posts_nothing():
    t = FakeTransport(matched=True)
    ch = CommandChannel(transport=t, dll=Path("llmb_cmd.dll"))
    with pytest.raises(NotReady):
        ch.post(Recipe(1, 8))
    assert t.sent == []


def test_479_not_ready_until_the_dll_reports():
    t = FakeTransport(matched=None)       # injected, no log line yet
    ch = CommandChannel(transport=t, dll=Path("llmb_cmd.dll"))
    ch.open()
    assert not ch.ready()
    with pytest.raises(NotReady):
        ch.post(Recipe(1, 8))


def test_479_dll_log_reads_only_this_games_lines(tmp_path):
    log = tmp_path / "llmb_cmd.log"
    log.write_text("llmb_cmd ready: signatures matched, pipe x\nLLMB|v5|dll|ack|seq=1|ctor=0x1\n")
    d = cmdchannel.DllLog(log)
    assert d.signatures_matched() is None and d.acks() == []
    with open(log, "a") as fh:
        fh.write("llmb_cmd ready: signatures matched, pipe y\nLLMB|v5|dll|ack|seq=1|ctor=0x2|posted=1\n"
                 "LLMB|v5|dll|refused|seq=2|bad arg 0\nLLMB|v5|dll|ack|seq=3")
    assert d.signatures_matched() is True
    assert d.acks() == ["LLMB|v5|dll|ack|seq=1|ctor=0x2|posted=1", "LLMB|v5|dll|refused|seq=2|bad arg 0"]
    with open(log, "a") as fh:
        fh.write("|ctor=0x3|posted=0\n")
    assert d.acks() == ["LLMB|v5|dll|ack|seq=3|ctor=0x3|posted=0"]


def test_479_negative_dll_log_reports_a_refused_image(tmp_path):
    """A DLL built for another image logs that it refused; that is False, never 'not yet'."""
    log = tmp_path / "llmb_cmd.log"
    d = cmdchannel.DllLog(log)
    assert d.signatures_matched() is None
    log.write_text("signature mismatch: session_post at rva 0x22ce230\n"
                   "signatures did not match; doing nothing\n")
    assert d.signatures_matched() is False


def test_479_recipe_for_builds_a_confirmed_layout():
    r = cmdchannel.recipe_for("CPauseGame", pe_timestamp=1797266916)
    assert (r.ctor_rva, r.size, r.args) == (0xE57930, 80, (USER, 0, 0))
    assert len(r.pack()) == 128


def test_479_recipe_for_lays_out_a_blob_struct():
    r = cmdchannel.recipe_for("CChangeProductionLinePriorityCommand", allow_static=True,
                              line_id=141, line_type=56, priority=0)
    assert r.args == (Blob(0), 0) and r.blob == bytes(8) + struct.pack("<II", 56, 141)  # type first


def test_479_negative_recipe_for_refuses_what_the_rig_has_not_confirmed():
    """A layout read only from disassembly, one for another game build, and one whose arguments
    recipe v2 cannot carry are all refused, so nothing unproven reaches the game by default."""
    with pytest.raises(ValueError, match="not confirmed"):
        cmdchannel.recipe_for("CCancelMovementCommand", unit_type=51, unit_id=256)   # static (#528)
    lay = copy.deepcopy(cmdchannel.load_layouts())       # and a confirmed one, once it is not
    lay["commands"]["CChangeProductionLinePriorityCommand"]["status"] = "static"
    with pytest.raises(ValueError, match="not confirmed"):
        cmdchannel.recipe_for("CChangeProductionLinePriorityCommand", layouts=lay, line_id=1,
                              line_type=56, priority=0)
    with pytest.raises(ValueError, match="needs line_type"):
        cmdchannel.recipe_for("CRemoveProductionLineCommand", line_id=141)
    with pytest.raises(ValueError, match="PE timestamp"):
        cmdchannel.recipe_for("CPauseGame", pe_timestamp=1)
    odd = copy.deepcopy(cmdchannel.load_layouts())       # a pointer argument no recipe can carry
    odd["commands"]["CPauseGame"]["args"] = [{"name": "scope", "kind": "ptr_object"}]
    with pytest.raises(ValueError, match="cannot be carried"):
        cmdchannel.recipe_for("CPauseGame", layouts=odd)


def test_479_layouts_file_is_well_formed():
    lay = cmdchannel.load_layouts()
    for name, cmd in lay["commands"].items():
        assert cmd["status"] in ("confirmed", "static", "unsafe"), name
        made_by = "factory_rva" if cmd.get("mode") == "factory" else "ctor_rva"     # #481
        assert int(cmd[made_by], 16) > 0 and cmd["size"] >= 0x28, name
        if cmd["status"] != "static":                    # the rig's word needs the rig's evidence
            assert cmd["evidence"], name


def test_479_factory_recipe_carries_field_writes():
    r = Recipe.from_factory(0xA5C350, 0xF0, {0x28: (4, 2), 0x34: (4, 1234), 0xE8: (4, 7)})
    blob = r.pack(seq=3)
    assert struct.unpack_from("<I", blob, 20)[0] == cmdchannel.FLAG_FACTORY
    assert struct.unpack_from("<I", blob, 16)[0] == 0          # no constructor arguments
    assert [struct.unpack_from("<HBxI", blob, 64 + 8 * i) for i in range(4)] == [
        (0x28, 4, 2), (0x34, 4, 1234), (0xE8, 4, 7), (0, 0, 0)]


def test_479_negative_factory_fields_cannot_touch_the_base_or_overrun():
    """The CCommand base (sender, tick) is the session's to fill, and a write past the object would
    corrupt the heap: both are refused before anything is sent."""
    with pytest.raises(ValueError):
        Recipe.from_factory(1, 0x30, {0x0C: (4, 1)})
    with pytest.raises(ValueError):
        Recipe.from_factory(1, 0x30, {0x2E: (4, 1)})
    with pytest.raises(ValueError):
        Recipe.from_factory(1, 0x30, {0x28: (3, 1)})
    with pytest.raises(ValueError):
        Recipe.from_factory(1, 0x100, {0x28 + 4 * i: (4, i) for i in range(9)})


def test_479_dll_log_judges_only_this_games_verdict(tmp_path):
    """Read from the whole log (attach), an old game's ready line or refusal must not decide this
    game, and the newest verdict for this pid wins."""
    log = tmp_path / "llmb_cmd.log"
    log.write_text("llmb_cmd ready: signatures matched, pipe \\\\.\\pipe\\llmb-cmd-5\n"
                   "signatures did not match; doing nothing (pid 7)\n")
    d = cmdchannel.DllLog(log, pid=7)
    d.start = 0
    assert d.signatures_matched() is False
    with open(log, "a") as fh:
        fh.write("llmb_cmd ready: signatures matched, pipe \\\\.\\pipe\\llmb-cmd-7\n")
    assert d.signatures_matched() is True
    other = cmdchannel.DllLog(log, pid=9)
    other.start = 0
    assert other.signatures_matched() is None


def test_479_negative_a_second_copy_in_the_same_game_is_not_ready(tmp_path):
    """A second DLL injected into a game that already has one does nothing (its swapchain probe made
    the Steam overlay and the first hook call each other until the stack overflowed, crash
    hoi4_20261225_071314); the channel reads that as not ready, never as ready."""
    log = tmp_path / "llmb_cmd.log"
    d = cmdchannel.DllLog(log)
    log.write_text("llmb_cmd is already loaded in this game; doing nothing (pid 3)\n")
    assert d.signatures_matched() is False


def test_479_confirmed_production_layouts_put_the_type_first():
    """The rig showed the engine's own check refuse a line given id-first and accept it type-first;
    the confirmed recipes lay the blob out the way that passed."""
    r = cmdchannel.recipe_for("CSetProductionLineAmountToProduceCommand", line_type=56, line_id=141,
                              amount=500)
    assert (r.ctor_rva, r.size) == (0x11D79D0, 56)
    assert r.blob == bytes(8) + struct.pack("<II", 56, 141) and r.args == (Blob(0), 500)
    r = cmdchannel.recipe_for("CRemoveProductionLineCommand", line_type=56, line_id=141)
    assert (r.ctor_rva, r.size, r.args) == (0x11D6770, 48, (Blob(0),))
