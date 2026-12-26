"""#537: COrderGroupCommand, usable only behind the class-test guard of #542. The builder
(ordergroup.py) takes the theatre and the divisions from a save and refuses what the engine would
not; the layout needs the class tests, in ``recipe_for`` and again in the DLL (FLAG_CLASS_TESTS).
Nothing here is posted into a game: the layout is ``static`` until rehearsal 10."""

import copy
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from hoi4_harness import cmdchannel, ordergroup

ROOT = Path(__file__).resolve().parents[1]


def _save(tag="HAI", extra=""):
    return ("HOI4txt\ndate=\"1945.3.1.1\"\ncountries={\n"
            f"\t{tag}={{\n\t\ttheatres={{\n"
            "\t\t\ttheatre={\n\t\t\t\tid={ id=1 type=67 }\n"
            "\t\t\t\torders_group={\n\t\t\t\t\tid={ id=15318 type=53 }\n\t\t\t\t\tname=\"Army 1\"\n"
            "\t\t\t\t\tmember={ unit={ id=276 type=51 } }\n"
            "\t\t\t\t\tmember={ unit={ id=277 type=51 } }\n"
            "\t\t\t\t\tmember={ request={ id=9 type=51 } }\n\t\t\t\t}\n\t\t\t}\n"
            "\t\t\ttheatre={\n\t\t\t\tid={ id=2 type=67 }\n"
            "\t\t\t\torders_group={\n\t\t\t\t\tid={ id=15400 type=53 }\n\t\t\t\t\tname=\"Army 2\"\n"
            "\t\t\t\t\tmember={ unit={ id=300 type=51 } }\n\t\t\t\t}\n\t\t\t}\n"
            f"{extra}"
            "\t\t}\n\t}\n"
            "\tENG={\n\t\ttheatres={\n\t\t\ttheatre={\n\t\t\t\tid={ id=7 type=67 }\n"
            "\t\t\t\torders_group={\n\t\t\t\t\tid={ id=1 type=53 }\n\t\t\t\t\tname=\"BEF\"\n"
            "\t\t\t\t\tmember={ unit={ id=17237 type=51 } }\n\t\t\t\t}\n\t\t\t}\n\t\t}\n\t}\n"
            "}\n")


def test_537_the_theatre_and_the_divisions_come_from_the_save():
    got = ordergroup.theatres(_save(), "hai")
    assert [(t.id, t.type, [(a.id, a.type, a.name, a.divisions) for a in t.armies]) for t in got] == [
        (1, 67, [(15318, 53, "Army 1", ((51, 276), (51, 277)))]),      # the request is no division
        (2, 67, [(15400, 53, "Army 2", ((51, 300),))])]
    assert ordergroup.placement(_save(), "HAI", 1, [277, 276]) == {
        "theatre_type": 67, "theatre_id": 1, "unit_type": [51, 51], "unit_id": [277, 276]}


@pytest.mark.parametrize("theatre, divisions, why", [
    (2, [276], "division 276 is in theatre 1, not 2"),        # the engine skips this test for an AI country
    (1, [17237], "division 17237 is in no army of HAI"),      # another country's division
    (1, [9], "division 9 is in no army of HAI"),              # a reinforcement request
    (15318, [276], "HAI has no theatre 15318"),               # the army's id of the crash is no theatre
    (3, [276], "HAI has no theatre 3"),
    (1, [], "no division named"),
    (1, [276, 276], "named twice"),
    (1, list(range(7)), "do not fit one post"),
])
def test_537_what_the_save_does_not_show_is_refused(theatre, divisions, why):
    with pytest.raises(ordergroup.OrderGroupError, match=why):
        ordergroup.placement(_save(), "HAI", theatre, divisions)


def test_537_a_theatre_of_another_type_or_a_save_that_cannot_be_read_is_refused():
    odd = _save(extra="\t\t\ttheatre={\n\t\t\t\tid={ id=5 type=53 }\n\t\t\t\torders_group={\n"
                      "\t\t\t\t\tid={ id=1 type=53 }\n\t\t\t\t\tname=\"x\"\n"
                      "\t\t\t\t\tmember={ unit={ id=400 type=51 } }\n\t\t\t\t}\n\t\t\t}\n")
    with pytest.raises(ordergroup.OrderGroupError, match="theatre 5 has type 53 in the save, not 67"):
        ordergroup.placement(odd, "HAI", 5, [400])
    assert ordergroup.placement(odd, "HAI", 1, [276])["theatre_id"] == 1       # the rest still reads
    with pytest.raises(ordergroup.OrderGroupError, match="not a text save"):
        ordergroup.placement("HOI4bin" + _save()[7:], "HAI", 1, [276])
    with pytest.raises(ordergroup.OrderGroupError, match="no country GER"):
        ordergroup.placement(_save(), "GER", 1, [276])
    # the tag as a key outside the countries block is not the country
    stray = _save().replace("\tHAI={", "\tXXX={", 1) + "other={\n\tHAI={\n\t\ttheatres={\n" \
        "\t\t\ttheatre={\n\t\t\t\tid={ id=1 type=67 }\n\t\t\t}\n\t\t}\n\t}\n}\n"
    with pytest.raises(ordergroup.OrderGroupError, match="no country HAI"):
        ordergroup.placement(stray, "HAI", 1, [276])
    # a member with an army's or a theatre's handle type, a division listed twice, an id as text
    with pytest.raises(ordergroup.OrderGroupError, match="division 277 has type 53"):
        ordergroup.placement(_save().replace("id=277 type=51", "id=277 type=53"), "HAI", 1, [277])
    with pytest.raises(ordergroup.OrderGroupError, match="division 300 is in the save more than once"):
        ordergroup.placement(_save().replace("id=277 type=51", "id=300 type=51"), "HAI", 1, [300])
    with pytest.raises(ordergroup.OrderGroupError, match="whole numbers"):
        ordergroup.placement(_save(), "HAI", 1, ["276"])
    with pytest.raises(ordergroup.OrderGroupError, match="no theatres"):
        ordergroup.placement(_save().replace("\t\ttheatres={", "\t\tfronts={", 1), "HAI", 1, [276])


class _Game:
    """A transport that answers as the DLL does. ``state``: the words a state read carries;
    ``post``: the words a post's ack carries (None: no answer)."""

    def __init__(self, state="|check=wrapper|lax=1", post="|check=wrapper|lax=1", refuse="",
                 version=4):
        self.state, self.post, self.refuse, self.lines, self.sent = state, post, refuse, [], []
        self.version = version

    def inject(self, dll): ...

    def signatures_matched(self):
        return True

    def recipe_version(self):
        return self.version

    def send(self, message):
        seq, ctor = struct.unpack_from("<II", message, 4)
        flags = struct.unpack_from("<I", message, 20)[0]
        if flags & cmdchannel.FLAG_STATE:
            if self.state is not None:
                self.lines.append(f"LLMB|v5|dll|ack|seq={seq}|ctor=0x0|posted=0|guard=0|state=1"
                                  f"{self.state}|us=0|paused=1|speed=2")
            return
        self.sent.append(message)
        if self.refuse:
            self.lines.append(f"LLMB|v5|dll|refused|seq={seq}|{self.refuse}")
        elif self.post is not None:
            self.lines.append(f"LLMB|v5|dll|ack|seq={seq}|ctor=0x{ctor:x}|posted=1|guard=0"
                              f"{self.post}|us=5|paused=1|speed=2")

    def acks(self):
        out, self.lines = self.lines, []
        return out


def _channel(game):
    ch = cmdchannel.CommandChannel(game, Path("x.dll"))
    ch.adopt()
    real = ch.post_wait
    ch.post_wait = lambda recipe, timeout=5.0, **kw: real(recipe, 0.05, sleep=lambda s: None)
    ch.class_tests_on = lambda timeout=5.0, **kw: cmdchannel.CommandChannel.class_tests_on(
        ch, 0.05, sleep=lambda s: None)
    return ch


def _entries(message: bytes) -> list[tuple[int, int, int]]:
    blob = message[136:256]
    return [e for e in (struct.unpack_from("<HBxI", blob, 8 * i) for i in range(15)) if e[1]]


def test_537_the_post_is_made_only_behind_the_class_tests():
    game = _Game()
    ack = ordergroup.post(_channel(game), _save(), "HAI", 1, [276], unproven=True)
    assert ack.posted and ack.check == "wrapper"
    (message,) = game.sent
    magic, flags = struct.unpack_from("<I", message, 0)[0], struct.unpack_from("<I", message, 20)[0]
    assert flags == cmdchannel.FLAG_FACTORY | cmdchannel.FLAG_CLASS_TESTS
    assert magic == cmdchannel.RECIPE4_MAGIC         # a DLL that does not know the flag refuses it
    assert _entries(message) == [(0x28, 1, 0), (0x48, 4, 67), (0x4C, 4, 1),
                                 (0x30, cmdchannel.OP_APPEND8, 51), (0x30, cmdchannel.OP_HIGH, 276)]
    # negatives: each of these posts nothing
    for state in ("|check=raw|lax=1", "", None):         # raw path, a DLL from before #542, silence
        game = _Game(state=state)
        with pytest.raises(ordergroup.OrderGroupError, match="does not validate through the engine"):
            ordergroup.post(_channel(game), _save(), "HAI", 1, [276], unproven=True)
        assert game.sent == []
    game = _Game(version=3)                              # a v3 DLL would ignore the flag: not sent
    with pytest.raises(cmdchannel.NotReady, match="takes recipe v3, this command needs v4"):
        ordergroup.post(_channel(game), _save(), "HAI", 1, [276], unproven=True)
    assert game.sent == []
    game = _Game()
    with pytest.raises(ordergroup.OrderGroupError, match="not confirmed in the rig"):
        ordergroup.post(_channel(game), _save(), "HAI", 1, [276])          # static: not without the word
    with pytest.raises(ordergroup.OrderGroupError, match="division 300 is in theatre 2, not 1"):
        ordergroup.post(_channel(game), _save(), "HAI", 1, [300], unproven=True)
    assert game.sent == []


def test_537_the_layout_must_ask_for_the_class_tests_and_the_ack_must_show_them():
    bare = copy.deepcopy(cmdchannel.load_layouts())
    del bare["commands"]["COrderGroupCommand"]["needs"]
    game = _Game()
    with pytest.raises(ordergroup.OrderGroupError, match="does not ask for the class tests"):
        ordergroup.post(_channel(game), _save(), "HAI", 1, [276], unproven=True, layouts=bare)
    assert game.sent == []
    unsafe = copy.deepcopy(cmdchannel.load_layouts())
    unsafe["commands"]["COrderGroupCommand"]["status"] = "unsafe"
    with pytest.raises(ordergroup.OrderGroupError, match="unsafe"):
        ordergroup.post(_channel(game), _save(), "HAI", 1, [276], unproven=True, layouts=unsafe)
    assert game.sent == []
    # the DLL's own refusal comes back as the ack; a post acked on the raw path is an error
    game = _Game(refuse="class tests are off on this thread")
    ack = ordergroup.post(_channel(game), _save(), "HAI", 1, [276], unproven=True)
    assert ack.refused == "class tests are off on this thread" and not ack.posted
    game = _Game(post="|check=raw|lax=1")
    with pytest.raises(ordergroup.OrderGroupError, match="not checked through the engine's wrapper"):
        ordergroup.post(_channel(game), _save(), "HAI", 1, [276], unproven=True)
    # no ack in time: cmdchannel.Pending, falsy, with the post's sequence number (#681)
    late = ordergroup.post(_channel(_Game(post=None)), _save(), "HAI", 1, [276], unproven=True)
    assert isinstance(late, cmdchannel.Pending) and not late


def test_537_a_need_this_harness_does_not_know_is_refused():
    odd = copy.deepcopy(cmdchannel.load_layouts())
    odd["commands"]["COrderGroupCommand"]["needs"] = "something_else"
    with pytest.raises(ValueError, match="needs 'something_else'"):
        cmdchannel.recipe_for("COrderGroupCommand", layouts=odd, allow_static=True, class_tests=True,
                              theatre_type=67, theatre_id=1, unit_type=[51], unit_id=[276])
    # and no other layout carries the flag: it is this entry's need that sets it
    r = cmdchannel.recipe_for("CAutosave", class_tests=True, flag=1)
    assert not r.flags & cmdchannel.FLAG_CLASS_TESTS


def test_537_the_log_says_whether_the_dll_takes_recipe_v4(tmp_path):
    log = tmp_path / "llmb_cmd.log"
    log.write_text("llmb_cmd recipe v3 (pid 11)\nllmb_cmd recipe v4 (pid 12)\n"
                   "llmb_cmd ready: signatures matched, pipe llmb-cmd-11\n")
    seen = cmdchannel.DllLog(log, pid=11)
    seen.start = 0
    assert seen.recipe_version() == 3                # negative: the v4 line is another game's
    with open(log, "a") as fh:
        fh.write("llmb_cmd recipe v4 (pid 11)\n")
    assert seen.recipe_version() == 4
    plain = cmdchannel.recipe_for("CAutosave", flag=1)
    assert plain.wire == 2 and struct.unpack_from("<I", plain.pack(), 0)[0] == cmdchannel.RECIPE_MAGIC


def _cc() -> str | None:
    for cand in (os.environ.get("LLMB_CC"), "clang"):
        if cand and shutil.which(cand):
            return shutil.which(cand)
    return None


_SIGNATURES = (
    "#define LLMB_PE_TIMESTAMP 1u\nextern char __ImageBase;\n"
    "#define T_RVA(s) ((uintptr_t)&(s) - (uintptr_t)&__ImageBase)\n"
    "unsigned char t_wrapper(void *, unsigned long long);\nunsigned char t_is_main(void);\n"
    "unsigned char t_post(void *, void *, unsigned char);\nextern unsigned char t_class_byte;\n"
    "void *t_factory(void);\nextern void *t_game, *t_idler;\nextern void *t_idler_vtable[];\n"
    "#define LLMB_SESSION_POST_RVA T_RVA(t_post)\n"
    "static const unsigned char LLMB_SESSION_POST_SIG[] = {0};\n"
    "#define LLMB_OPERATOR_NEW_RVA T_RVA(t_factory)\n"
    "static const unsigned char LLMB_OPERATOR_NEW_SIG[] = {0};\n"
    "#define LLMB_LOCAL_USER_RVA T_RVA(t_factory)\n"
    "static const unsigned char LLMB_LOCAL_USER_SIG[] = {0};\n"
    "#define LLMB_GAME_GLOBAL_RVA T_RVA(t_game)\n#define LLMB_SINK_SINGLETON_RVA T_RVA(t_idler)\n"
    "#define LLMB_SINK_VTABLE_OFFSET 0x88u\n#define LLMB_VALID_VTABLE_OFFSET 0x48u\n"
    "#define LLMB_INGAME_IDLER_VTABLE_RVA T_RVA(t_idler_vtable)\n"
    "#define LLMB_HAVE_WRAPPER 1\n#define LLMB_VALIDATE_RVA T_RVA(t_wrapper)\n"
    "static const unsigned char LLMB_VALIDATE_SIG[] = {0};\n"
    "#define LLMB_MAIN_THREAD_RVA T_RVA(t_is_main)\n"
    "static const unsigned char LLMB_MAIN_THREAD_SIG[] = {0};\n"
    "#define LLMB_CLASS_BYTE_RVA T_RVA(t_class_byte)\n")


@pytest.mark.skipif(sys.platform != "win32", reason="the DLL is a Windows build")
def test_537_the_dll_does_not_build_a_flagged_command_off_the_wrapper_path(tmp_path):
    """post_command compiled against a stand-in engine: with FLAG_CLASS_TESTS a wrong-class handle
    is refused by the wrapper's check on the main thread, and off it the command is not built at
    all. Negative, in the same program: without the flag the wrong-class command is posted there.
    Skipped without the toolchain (LLMB_CC or clang)."""
    cc = _cc()
    if cc is None:
        pytest.skip("no C compiler (set LLMB_CC to the llvm-mingw clang)")
    (tmp_path / "signatures.h").write_text(_SIGNATURES, encoding="utf-8")
    exe = tmp_path / "t.exe"
    made = subprocess.run(
        [cc, "--target=x86_64-w64-windows-gnu", "-O1", "-w", "-I", str(tmp_path),
         str(ROOT / "tests" / "data" / "llmb_cmd_needs.c"), "-o", str(exe),
         "-I", str(ROOT / "mod" / "command_dll"), "-static-libgcc", "-lkernel32", "-luser32",
         "-ld3d11", "-ldxgi"], capture_output=True, text=True)
    assert made.returncode == 0, made.stderr
    run = subprocess.run([str(exe), str(tmp_path / "acks.log")], capture_output=True, text=True,
                         timeout=60)
    assert run.returncode == 0 and run.stdout.strip() == "ok 7", run.stdout + run.stderr
    acks = [cmdchannel.parse_ack(line) for line in (tmp_path / "acks.log").read_text().splitlines()]
    assert [(a.seq, a.posted, a.guard, a.check, a.refused) for a in acks[:5]] == [
        (1, False, True, "wrapper", ""),
        (2, True, False, "wrapper", ""),
        (3, False, False, "", "class tests are off on this thread"),
        (4, False, False, "", "class tests are off on this thread"),
        (5, True, False, "raw", "")]
    tail = (tmp_path / "acks.log").read_text().splitlines()[5:]
    assert "refused|seq=6|malformed recipe" in tail[0] and "refused|seq=7|malformed recipe" in tail[1]
