"""#709: the command DLL's Present hook and action builder, and its compile without warnings.

- A failed VirtualProtect on the Present slot is logged and leaves the slot as the game had it
  (tests/data/llmb_cmd_709.c, with VirtualProtect and D3D11CreateDeviceAndSwapChain stood in).
- The action constructor's by-reference arguments are a block from the game's operator_new
  that outlives build_action, not stack locals; whether the constructor copies them is recorded
  as unproven in docs/unit-commands.md.
- build_event and build_named pass the country by reference the same way (a block from
  operator_new), not as a stack local.
- llmb_cmd.c compiles with the build's own line plus -Werror (build.WARNINGS are -Wall -Wextra),
  with every optional part of signatures.h in and with none of it.

The compiled tests run on Windows with the llvm-mingw clang (LLMB_CC); under CI a missing
compiler fails them (tests/llmb_cc.py, #685).
"""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
from pathlib import Path

import pytest

from llmb_cc import require_cc

ROOT = Path(__file__).resolve().parents[1]
DLL = ROOT / "mod" / "command_dll"
SOURCE = (DLL / "llmb_cmd.c").read_text(encoding="utf-8")
windows = pytest.mark.skipif(sys.platform != "win32", reason="the DLL is a Windows build")


def _build_module():
    spec = importlib.util.spec_from_file_location("llmb_build", DLL / "build.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _function(name: str) -> str:
    start = SOURCE.index(f"static int {name}(") if f"static int {name}(" in SOURCE else \
        SOURCE.index(f"static void *{name}(")
    return SOURCE[start:SOURCE.index("\n}\n", start)]


# --- source checks (every platform) ------------------------------------------------------------

def test_709_virtualprotect_failure_returns_before_the_slot_is_written():
    body = _function("install_present_hook")
    guard = body.index("if (!VirtualProtect(&vtbl[8]")
    write = body.index("vtbl[8] = (void *)present_hook")
    assert guard < write
    failed = body[guard:body.index("}", guard)]
    assert "llmb_log(" in failed and "return 1;" in failed
    # the restore is checked too, and its failure logged
    assert re.search(r"if \(!VirtualProtect\(&vtbl\[8\], sizeof\(void \*\), old,", body)


def test_709_no_function_is_named_logf():
    assert not re.search(r"\blogf\s*\(", SOURCE)


def test_709_action_arguments_are_not_stack_locals():
    body = _function("build_action")
    assert "action_args_t *a = ((opnew_t)RVA(LLMB_OPERATOR_NEW_RVA))(sizeof *a)" in body
    assert "&a->actor" in body and "&a->target" in body and "&a->when" in body
    assert "&actor" not in body and "&target" not in body and "&when" not in body


@pytest.mark.parametrize("name, held", [("build_event", "held"), ("build_named", "tag")])
def test_709_the_country_by_reference_is_not_a_stack_local(name, held):
    """build_event and build_named pass the country by reference too: a 4-byte block from the
    game's operator_new, null-checked, never a stack local (the hosts in tests/data,
    llmb_cmd_desk.c and llmb_cmd_named.c, check the constructor got that block)."""
    body = _function(name)
    assert f"int32_t *{held} = ((opnew_t)RVA(LLMB_OPERATOR_NEW_RVA))(sizeof *{held})" in body
    assert f"if (!{held}) {{ *why = \"operator_new null\"; return NULL; }}" in body
    assert f"(uint64_t)(uintptr_t){held}," in body
    assert "(uintptr_t)&tag" not in body and "(uintptr_t)&held" not in body


def test_709_unit_commands_flags_the_action_constructor_copy_unproven():
    doc = (ROOT / "docs" / "unit-commands.md").read_text(encoding="utf-8")
    section = doc[doc.index("## The diplomatic action's arguments (#709)"):]
    section = section[:section.find("\n## ", 5) if "\n## " in section[5:] else len(section)]
    assert "unproven" in section
    assert "operator_new" in section and "never frees" in section and "32 bytes" in section


def test_709_the_build_line_carries_the_warnings():
    build = _build_module()
    line = build.compile_command("clang", Path("inc"), Path("x.dll"), ("-Werror",))
    assert {"-Wall", "-Wextra", "-Werror"} <= set(line)


# --- compiled (Windows, llvm-mingw) ------------------------------------------------------------

_BASE = (
    "#define LLMB_PE_TIMESTAMP 1797266916u\n"
    "#define LLMB_GENERIC_POST_RVA 0x1000u\n"
    "static const unsigned char LLMB_GENERIC_POST_SIG[] = {0x48};\n"
    "#define LLMB_SESSION_POST_RVA 0x1010u\n"
    "static const unsigned char LLMB_SESSION_POST_SIG[] = {0x48};\n"
    "#define LLMB_OPERATOR_NEW_RVA 0x1020u\n"
    "static const unsigned char LLMB_OPERATOR_NEW_SIG[] = {0x48};\n"
    "#define LLMB_LOCAL_USER_RVA 0x1030u\n"
    "static const unsigned char LLMB_LOCAL_USER_SIG[] = {0x48};\n"
    "#define LLMB_GAME_GLOBAL_RVA 0x2000u\n#define LLMB_SINK_SINGLETON_RVA 0x2008u\n"
    "#define LLMB_SINK_VTABLE_OFFSET 0x88u\n#define LLMB_VALID_VTABLE_OFFSET 0x48u\n"
    "#define LLMB_INGAME_IDLER_VTABLE_RVA 0x2010u\n")
_CLOCK = (
    "#define LLMB_HAVE_CLOCK 1\n#define LLMB_PAUSE_EXEC_RVA 0x1040u\n"
    "static const unsigned char LLMB_PAUSE_EXEC_SIG[] = {0x48};\n"
    "#define LLMB_CLOCK_SINGLETON_RVA 0x2018u\n#define LLMB_PAUSED_VTABLE_OFFSET 0x30u\n"
    "#define LLMB_SET_SPEED_RVA 0x1050u\n"
    "static const unsigned char LLMB_SET_SPEED_SIG[] = {0x48};\n"
    "#define LLMB_SPEED_GLOBAL_RVA 0x2020u\n#define LLMB_SPEED_OFFSET 0x10u\n")
_WRAPPER = (
    "#define LLMB_HAVE_WRAPPER 1\n#define LLMB_VALIDATE_RVA 0x1060u\n"
    "static const unsigned char LLMB_VALIDATE_SIG[] = {0x48};\n"
    "#define LLMB_MAIN_THREAD_RVA 0x1070u\n"
    "static const unsigned char LLMB_MAIN_THREAD_SIG[] = {0x48};\n"
    "#define LLMB_CLASS_BYTE_RVA 0x2028u\n")


def _header(body: str) -> str:
    return "#ifndef LLMB_SIGNATURES_H\n#define LLMB_SIGNATURES_H\n" + body + "#endif\n"


@windows
@pytest.mark.parametrize("parts", ["all", "none"])
def test_709_llmb_cmd_compiles_warning_free(tmp_path, parts):
    """The build's own line (build.compile_command) with -Werror, against a stand-in
    signatures.h shaped as gen_signatures.py writes it: with the clock and the wrapper, and
    without either, so every #ifdef branch is compiled."""
    cc = require_cc()
    body = _BASE + (_CLOCK + _WRAPPER if parts == "all" else "")
    (tmp_path / "signatures.h").write_text(_header(body), encoding="utf-8")
    line = _build_module().compile_command(cc, tmp_path, tmp_path / "llmb_cmd.dll", ("-Werror",))
    made = subprocess.run(line, capture_output=True, text=True)
    assert made.returncode == 0, made.stdout + made.stderr
    assert "warning" not in (made.stdout + made.stderr).lower()


_HOST_SIGNATURES = (
    "#define LLMB_PE_TIMESTAMP 1u\nextern char __ImageBase;\n"
    "#define T_RVA(s) ((uintptr_t)&(s) - (uintptr_t)&__ImageBase)\n"
    "unsigned char t_post(void *, void *, unsigned char);\n"
    "void *t_opnew(unsigned long long);\nextern void *t_game;\n"
    "#define LLMB_SESSION_POST_RVA T_RVA(t_post)\n"
    "static const unsigned char LLMB_SESSION_POST_SIG[] = {0};\n"
    "#define LLMB_OPERATOR_NEW_RVA T_RVA(t_opnew)\n"
    "static const unsigned char LLMB_OPERATOR_NEW_SIG[] = {0};\n"
    "#define LLMB_LOCAL_USER_RVA T_RVA(t_opnew)\n"
    "static const unsigned char LLMB_LOCAL_USER_SIG[] = {0};\n"
    "#define LLMB_GAME_GLOBAL_RVA T_RVA(t_game)\n#define LLMB_SINK_SINGLETON_RVA 0x1000u\n"
    "#define LLMB_SINK_VTABLE_OFFSET 0x88u\n#define LLMB_VALID_VTABLE_OFFSET 0x48u\n"
    "#define LLMB_INGAME_IDLER_VTABLE_RVA 0x1000u\n")


def _host(tmp_path: Path, mode: str) -> tuple[subprocess.CompletedProcess, str]:
    cc = require_cc()
    (tmp_path / "signatures.h").write_text(_HOST_SIGNATURES, encoding="utf-8")
    exe = tmp_path / "t709.exe"
    made = subprocess.run(
        [cc, "--target=x86_64-w64-windows-gnu", "-O1", "-w", "-I", str(tmp_path),
         str(ROOT / "tests" / "data" / "llmb_cmd_709.c"), "-o", str(exe), "-I", str(DLL),
         "-static-libgcc", "-lkernel32", "-luser32", "-ld3d11", "-ldxgi"],
        capture_output=True, text=True)
    assert made.returncode == 0, made.stderr
    log = tmp_path / "llmb_cmd.log"
    run = subprocess.run([str(exe), mode, str(log)], capture_output=True, text=True, timeout=60)
    return run, log.read_text() if log.exists() else ""


@windows
def test_709_a_failed_virtualprotect_is_logged_and_leaves_the_slot_alone(tmp_path):
    run, log = _host(tmp_path, "deny")
    assert run.returncode == 0 and run.stdout.strip() == "ok 12", run.stdout + run.stderr
    assert "VirtualProtect on the Present slot failed: 5" in log      # ERROR_ACCESS_DENIED


@windows
def test_709_control_a_writable_slot_is_hooked_and_made_read_only_again(tmp_path):
    run, log = _host(tmp_path, "allow")
    assert run.returncode == 0 and run.stdout.strip() == "ok 11", run.stdout + run.stderr
    assert "VirtualProtect" not in log


@windows
def test_709_the_action_arguments_outlive_build_action(tmp_path):
    """The stand-in action constructor keeps the pointers it is handed; after build_action
    returns and the stack is overwritten they still point into the 32-byte block from
    operator_new and still hold the actor, the target and the date (checks 9-12 of the host)."""
    run, _ = _host(tmp_path, "allow")
    assert run.returncode == 0, run.stdout + run.stderr
