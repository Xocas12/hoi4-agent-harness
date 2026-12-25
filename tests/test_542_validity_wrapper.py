"""#542: the command DLL asks a command whether it is valid through the engine's own wrapper, so
a handle of the wrong class is refused (``guard=1``) instead of read as the class the command
wants (the crash of #537). Offline: the wrapper is found by its shape, the DLL's validation path
is compiled against a stand-in engine, and the ack names the path taken."""

import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from cmdmap_helpers import VALID_OFFSET, build
from hoi4_harness import cmdchannel, cmdmap

ROOT = Path(__file__).resolve().parents[1]
EXE = Path(os.environ.get("HOI4_EXE", "C:/Program Files (x86)/Steam/steamapps/common/"
                                      "Hearts of Iron IV/hoi4.exe"))


def _engine(*, rest=1, slot=VALID_OFFSET, split_byte=False, predicate=True, wrappers=1):
    """``more`` for cmdmap_helpers.build: the engine's validity wrapper, the two functions that
    save-and-clear and restore the class-test byte, the byte itself, and the main-thread
    predicate with one assertion that asks it. The keywords break one fact each."""
    made = {}

    def more(b):
        byte = b.blob(bytes([rest]), 1)
        other = b.blob(b"\x01", 1)
        at = b.here()
        # movzx eax, byte [rip+byte]; mov [rcx], al; mov rax, rcx; mov byte [rip+byte], 0; ret
        save = b.func(b"\x0f\xb6\x05" + struct.pack("<i", byte - (at + 7)) + b"\x88\x01\x48\x8b\xc1"
                      + b"\xc6\x05" + struct.pack("<i", byte - (at + 19)) + b"\x00\xc3")
        at = b.here()
        back = other if split_byte else byte
        # movzx eax, byte [rcx]; mov [rip+byte], al; ret
        restore = b.func(b"\x0f\xb6\x01\x88\x05" + struct.pack("<i", back - (at + 9)) + b"\xc3")
        for _ in range(wrappers):
            at = b.here()
            head = bytes.fromhex("48895c2410574883ec20488bda488bf9488d4c2430")
            body = (head + b.call(at + len(head), save) + b"\x90\x48\x8b\x07\x48\x8b\xd3\x48\x8b\xcf"
                    + b"\xff\x50" + bytes([slot]) + b"\x0f\xb6\xd8\x48\x8d\x4c\x24\x30")
            made["wrapper"] = b.func(body + b.call(at + len(body), restore) + b"\xc3")
        if predicate:
            tls = b.blob(b"\0" * 8)
            getter = b.func(b"\x48\x8b\xc1\xc3")
            at = b.here()
            # sub rsp,0x28; lea rcx,[rip+tls]; call getter; movzx eax, byte [rax+0x20]; add rsp,0x28; ret
            made["main"] = b.func(b"\x48\x83\xec\x28\x48\x8d\x0d" + struct.pack("<i", tls - (at + 11))
                                  + b.call(at + 11, getter) + b"\x0f\xb6\x40\x20\x48\x83\xc4\x28\xc3")
            text = b.blob(b"\0" + cmdmap.MAIN_THREAD_ASSERT + b"\0", 1) + 1
            at = b.here()
            # call main; test al, al; jne +7; lea rax, [rip+text]; ret
            b.func(b.call(at, made["main"]) + b"\x84\xc0\x75\x07" + b.lea(at + 9, text) + b"\xc3")
        made["byte"] = byte

    return more, made


def test_542_the_wrapper_is_found_by_its_shape_with_the_byte_and_the_main_thread_predicate():
    more, made = _engine()
    got = cmdmap.validity_guard(build({"CPauseGame": ("ai",)}, also=more))
    assert got is not None
    assert got["rva"] == made["wrapper"] and got["byte_rva"] == made["byte"]
    assert got["main_thread_rva"] == made["main"]
    assert got["valid_vtable_offset"] == VALID_OFFSET and got["byte_at_rest"] == 1


@pytest.mark.parametrize("broken", [
    {"rest": 0},                    # the byte is not 1 at rest: not the byte this reading is of
    {"slot": 0x50},                 # the wrapper calls another slot than the AI's post wrapper
    {"split_byte": True},           # the save and the restore name two different bytes
    {"predicate": False},           # no main-thread predicate: the DLL could not tell its thread
    {"wrappers": 2},                # two functions of the shape: which one is not known
])
def test_542_negative_no_wrapper_unless_every_fact_agrees(broken):
    more, _made = _engine(**broken)
    assert cmdmap.validity_guard(build({"CPauseGame": ("ai",)}, also=more)) is None


def test_542_negative_an_image_without_the_wrapper_keeps_the_raw_call():
    assert cmdmap.validity_guard(build({"CPauseGame": ("ai",)})) is None


def test_542_the_installed_executable_has_the_wrapper_where_it_was_read():
    """The RVAs of the issue, for the build the layouts are for. Skipped where the game is not
    installed (CI) or is another build."""
    if not EXE.is_file():
        pytest.skip("hoi4.exe is not installed here")
    data = EXE.read_bytes()
    if cmdmap.read_image(data).timestamp != cmdchannel.load_layouts()["image"]["pe_timestamp"]:
        pytest.skip("the installed game is another build than the layouts")
    got = cmdmap.validity_guard(data)
    assert got is not None
    assert (got["rva"], got["byte_rva"], got["main_thread_rva"], got["valid_vtable_offset"],
            got["byte_at_rest"]) == (0x22e2ef0, 0x3146920, 0x2561120, 0x48, 1)
    # and the generator bakes them
    gen = subprocess.run([sys.executable, str(ROOT / "mod" / "command_dll" / "gen_signatures.py"),
                          str(EXE)], capture_output=True, text=True)
    assert gen.returncode == 0, gen.stderr
    for line in ("#define LLMB_HAVE_WRAPPER 1", "#define LLMB_VALIDATE_RVA 0x22e2ef0u",
                 "#define LLMB_MAIN_THREAD_RVA 0x2561120u", "#define LLMB_CLASS_BYTE_RVA 0x3146920u"):
        assert line in gen.stdout


def test_542_an_ack_names_the_validation_path_and_the_byte_after_it():
    ack = cmdchannel.parse_ack("LLMB|v5|dll|ack|seq=3|ctor=0x18d8430|posted=0|guard=1|check=wrapper"
                               "|lax=1|us=40|paused=1|speed=2")
    assert (ack.guard, ack.posted, ack.check, ack.lax, ack.paused, ack.speed) == (
        True, False, "wrapper", 1, True, 2)
    raw = cmdchannel.parse_ack("LLMB|v5|dll|ack|seq=4|ctor=0x1|posted=1|guard=0|check=raw|lax=-1"
                               "|us=40|paused=0|speed=2")
    assert (raw.check, raw.lax) == ("raw", None)
    # negative: an older DLL's line says neither, and an unknown word is not a path
    old = cmdchannel.parse_ack("LLMB|v5|dll|ack|seq=5|ctor=0x1|posted=1|guard=0|us=40")
    assert (old.check, old.lax) == ("", None)
    assert cmdchannel.parse_ack("LLMB|v5|dll|ack|seq=6|posted=1|check=maybe").check == ""


def test_542_the_dll_log_says_which_validation_this_game_has(tmp_path):
    log = tmp_path / "llmb_cmd.log"
    log.write_text("")
    seen = cmdchannel.DllLog(log, pid=11)
    assert seen.validation() == "raw"                       # nothing said yet
    log.write_text("llmb_cmd recipe v3 (pid 11)\nllmb_cmd validation wrapper (pid 12)\n"
                   "llmb_cmd ready: signatures matched, pipe llmb-cmd-11\n")
    assert seen.validation() == "raw"                       # negative: another game's line
    with open(log, "a") as fh:
        fh.write("llmb_cmd validation wrapper (pid 11)\n")
    assert seen.validation() == "wrapper"
    other = cmdchannel.DllLog(tmp_path / "other.log", pid=11)
    (tmp_path / "other.log").write_text("llmb_cmd validation raw (pid 11)\n")
    assert other.validation() == "raw"


def test_542_class_tests_are_on_only_when_a_state_read_says_wrapper():
    """The gate is the DLL's answer for this thread now, not the line it logged at load."""
    class T:
        def __init__(self, word):
            self.word, self.lines = word, []

        def inject(self, dll): ...

        def signatures_matched(self):
            return True

        def validation(self):
            return "wrapper"                         # compiled in, in every case below

        def send(self, message):
            seq = struct.unpack_from("<I", message, 4)[0]
            if self.word is not None:
                self.lines.append(f"LLMB|v5|dll|ack|seq={seq}|ctor=0x0|posted=0|guard=0|state=1"
                                  f"{self.word}|us=0|paused=1|speed=2")

        def acks(self):
            out, self.lines = self.lines, []
            return out

    def on(word):
        ch = cmdchannel.CommandChannel(T(word), Path("x.dll"))
        ch.adopt()
        return ch.class_tests_on(0.05, sleep=lambda s: None)

    assert on("|check=wrapper|lax=1") is True
    assert on("|check=raw|lax=1") is False           # Present is not on the main thread
    assert on("") is False                           # a DLL from before #542
    assert on(None) is False                         # no answer


def test_542_a_transport_that_says_nothing_is_raw():
    class Silent: ...

    class Says:
        def __init__(self, word):
            self.word = word

        def validation(self):
            return self.word

    assert cmdchannel.validation(Silent()) == "raw"
    assert cmdchannel.validation(Says("wrapper")) == "wrapper"
    assert cmdchannel.validation(Says("something else")) == "raw"


def _cc() -> str | None:
    for cand in (os.environ.get("LLMB_CC"), "clang"):
        if cand and shutil.which(cand):
            return shutil.which(cand)
    return None


_SIGNATURES = (
    "#define LLMB_PE_TIMESTAMP 1u\n"
    "unsigned char t_wrapper(void *, unsigned long long);\nunsigned char t_is_main(void);\n"
    "unsigned char t_post(void *, void *, unsigned char);\nextern unsigned char t_class_byte;\n"
    "#define LLMB_SESSION_POST_RVA ((uintptr_t)&t_post)\n"
    "static const unsigned char LLMB_SESSION_POST_SIG[] = {0};\n"
    "#define LLMB_OPERATOR_NEW_RVA 0x1000u\nstatic const unsigned char LLMB_OPERATOR_NEW_SIG[] = {0};\n"
    "#define LLMB_LOCAL_USER_RVA 0x1000u\nstatic const unsigned char LLMB_LOCAL_USER_SIG[] = {0};\n"
    "#define LLMB_GAME_GLOBAL_RVA 0x1000u\n#define LLMB_SINK_SINGLETON_RVA 0x1000u\n"
    "#define LLMB_SINK_VTABLE_OFFSET 0x88u\n#define LLMB_VALID_VTABLE_OFFSET 0x48u\n"
    "#define LLMB_INGAME_IDLER_VTABLE_RVA 0x1000u\n")
_WRAPPER = (
    "#define LLMB_HAVE_WRAPPER 1\n#define LLMB_VALIDATE_RVA ((uintptr_t)&t_wrapper)\n"
    "static const unsigned char LLMB_VALIDATE_SIG[] = {0};\n"
    "#define LLMB_MAIN_THREAD_RVA ((uintptr_t)&t_is_main)\n"
    "static const unsigned char LLMB_MAIN_THREAD_SIG[] = {0};\n"
    "#define LLMB_CLASS_BYTE_RVA ((uintptr_t)&t_class_byte)\n")


def _host(cc: str, folder: Path, signatures: str) -> subprocess.CompletedProcess:
    folder.mkdir()
    (folder / "signatures.h").write_text(signatures, encoding="utf-8")
    exe = folder / "t.exe"
    made = subprocess.run(
        [cc, "--target=x86_64-w64-windows-gnu", "-O1", "-w", "-I", str(folder),
         str(ROOT / "tests" / "data" / "llmb_cmd_guard.c"), "-o", str(exe),
         "-I", str(ROOT / "mod" / "command_dll"), "-static-libgcc", "-lkernel32", "-luser32",
         "-ld3d11", "-ldxgi"], capture_output=True, text=True)
    assert made.returncode == 0, made.stderr
    return subprocess.run([str(exe), str(folder / "acks.log")], capture_output=True, text=True,
                          timeout=60)


@pytest.mark.skipif(sys.platform != "win32", reason="the DLL is a Windows build")
def test_542_a_wrong_class_handle_is_acked_guard_1_through_the_wrapper(tmp_path):
    """The DLL's own validation path (command_valid, check_and_post) compiled into a small program
    against a stand-in engine. Skipped without the toolchain (LLMB_CC or clang)."""
    cc = _cc()
    if cc is None:
        pytest.skip("no C compiler (set LLMB_CC to the llvm-mingw clang)")
    run = _host(cc, tmp_path / "wrapper", _SIGNATURES + _WRAPPER)
    assert run.returncode == 0, run.stdout + run.stderr
    assert run.stdout.strip() == "ok 6", run.stdout          # every CHECK ran
    acks = [cmdchannel.parse_ack(line) for line in
            (tmp_path / "wrapper" / "acks.log").read_text().splitlines()]
    got = [(a.seq, a.posted, a.guard, a.check, a.lax) for a in acks]
    assert got == [
        (1, False, True, "wrapper", 1),     # another class's handle: refused by the engine's cast
        (2, True, False, "wrapper", 1),     # the right class: posted
        (3, False, True, "wrapper", 1),     # resolves to nothing: refused, as before
        (4, True, False, "raw", 1),         # negative control: off the main thread, the raw slot
        (5, False, True, "raw", 1),         # lets the wrong class through and stops only this
        (6, False, False, "raw", 1),        # a state read off the main thread: nothing posted
        (7, False, False, "wrapper", 1),    # and on it: the gate a caller reads first
    ]
    assert all(a.paused is True and a.speed == 2 for a in acks[:5])


@pytest.mark.skipif(sys.platform != "win32", reason="the DLL is a Windows build")
def test_542_negative_the_raw_slot_call_lets_the_wrong_class_through(tmp_path):
    """The same program built as the DLL was before (no wrapper in signatures.h): its first check,
    that a wrong-class handle is refused, fails."""
    cc = _cc()
    if cc is None:
        pytest.skip("no C compiler (set LLMB_CC to the llvm-mingw clang)")
    run = _host(cc, tmp_path / "raw", _SIGNATURES)
    assert run.returncode == 1 and run.stdout.startswith("FAILED line"), run.stdout + run.stderr
    first = cmdchannel.parse_ack((tmp_path / "raw" / "acks.log").read_text().splitlines()[0])
    assert (first.seq, first.posted, first.guard, first.check, first.lax) == (1, True, False, "raw", None)
