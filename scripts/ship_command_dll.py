"""Rebuild the ready-made command DLL that ships with the package.

    python scripts/ship_command_dll.py [--exe "<install>/hoi4.exe"] [--cc <clang>]

Run it after any change to mod/command_dll/llmb_cmd.c, gen_signatures.py, build.py or
src/hoi4_harness/cmdmap.py, and after a game patch. It reads hoi4.exe (read only), writes
``signatures.h``, ``llmb_cmd.dll`` and ``manifest.json`` under
src/hoi4_harness/data/command_dll/<game version>/, and needs the pinned llvm-mingw of the Windows CI
job (.github/workflows/ci.yml): CI rebuilds the DLL from these files and compares the bytes.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hoi4_harness import shipped_dll  # noqa: E402
from hoi4_harness.setup_model import find_install  # noqa: E402


def build_module():
    spec = importlib.util.spec_from_file_location("llmb_dll_build", ROOT / "mod" / "command_dll" / "build.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def compiler_version(cc: str) -> str:
    done = subprocess.run([cc, "--version"], capture_output=True, text=True, check=True)
    return done.stdout.splitlines()[0]


def pe_timestamp(exe: Path) -> int:
    with exe.open("rb") as handle:
        head = handle.read(4096)
    return struct.unpack_from("<I", head, struct.unpack_from("<I", head, 0x3C)[0] + 8)[0]


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--exe", type=Path)
    ap.add_argument("--cc")
    a = ap.parse_args(argv)
    exe = a.exe or (find_install() or Path(".")) / "hoi4.exe"
    settings = json.loads((exe.parent / "launcher-settings.json").read_text(encoding="utf-8-sig"))
    version = str(settings["rawVersion"])
    build = build_module()
    cc = build.find_cc(a.cc)
    out = shipped_dll.SHIPPED / version
    out.mkdir(parents=True, exist_ok=True)
    gen = subprocess.run([sys.executable, str(build.HERE / "gen_signatures.py"), str(exe)],
                         capture_output=True, text=True)
    if gen.returncode:
        sys.stderr.write(gen.stderr)
        return gen.returncode
    (out / "signatures.h").write_bytes(gen.stdout.replace("\r\n", "\n").encode("utf-8"))
    dll = out / shipped_dll.DLL
    done = subprocess.run(build.compile_command(cc, out, dll, ("-Werror",)))
    if done.returncode:
        return done.returncode
    manifest = {
        "game_version": version,
        "exe": {"sha256": shipped_dll.file_sha256(exe), "size": exe.stat().st_size,
                "pe_timestamp": pe_timestamp(exe)},
        "dll_sha256": shipped_dll.file_sha256(dll),
        "sources": shipped_dll.source_hashes(),
        "compiler": compiler_version(cc),
        "built_with": "python scripts/ship_command_dll.py",
    }
    (out / shipped_dll.MANIFEST).write_bytes((json.dumps(manifest, indent=2) + "\n").encode("utf-8"))
    print(f"shipped {dll} ({dll.stat().st_size} bytes) for game {version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
