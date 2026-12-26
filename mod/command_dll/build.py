"""Build llmb_cmd.dll with llvm-mingw (no MSVC). Writes only to the output directory given.

    python mod/command_dll/build.py --exe "<install>/hoi4.exe" --out <dir> [--cc <clang>]

Generates signatures.h from the executable (read-only), then compiles the free-standing DLL. The
compiler is found from --cc, $LLMB_CC, or clang on PATH. Nothing is written to the game install.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def find_cc(explicit: str | None) -> str:
    for cand in (explicit, os.environ.get("LLMB_CC"), "clang"):
        if cand and shutil.which(cand):
            return shutil.which(cand)
    raise SystemExit("no C compiler found (pass --cc, set LLMB_CC, or put clang on PATH)")


# The warnings the DLL is held to (#709, #685): CI builds it with these and -Werror.
WARNINGS = ("-Wall", "-Wextra")


def compile_command(cc: str, include: Path, dll: Path, extra: tuple[str, ...] = ()) -> list[str]:
    """The one compile line of llmb_cmd.dll: `include` holds signatures.h."""
    return [cc, "--target=x86_64-w64-windows-gnu", "-O2", "-shared", "-municode", *WARNINGS, *extra,
            "-I", str(include), str(HERE / "llmb_cmd.c"),
            "-o", str(dll), "-static-libgcc", "-lkernel32", "-luser32", "-ld3d11", "-ldxgi"]


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--exe", required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--cc", default=None)
    a = ap.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    gen = subprocess.run([sys.executable, str(HERE / "gen_signatures.py"), a.exe],
                         capture_output=True, text=True)
    if gen.returncode:
        sys.stderr.write(gen.stderr)
        return gen.returncode
    (a.out / "signatures.h").write_text(gen.stdout, encoding="utf-8")
    cc = find_cc(a.cc)
    dll = a.out / "llmb_cmd.dll"
    cmd = compile_command(cc, a.out, dll)
    print(" ".join(cmd))
    r = subprocess.run(cmd)
    if r.returncode == 0:
        print(f"built {dll} ({dll.stat().st_size} bytes)")
    return r.returncode


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
