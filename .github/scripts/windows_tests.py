#!/usr/bin/env python3
"""The test files the Windows CI job runs (#685), one per line.

- The command DLL's tests: every file that builds mod/command_dll/llmb_cmd.c through
  tests/llmb_cc.require_cc (under CI a missing compiler fails them).
- The Windows-only tests: every file with a test skipped off Windows
  (``sys.platform != "win32"`` or ``os.name != "nt"``).
- The files that say ``WINDOWS_CI = True``: tests that run everywhere but whose fault lives on
  Windows (#1575: a file another process reads cannot be deleted there), so they must run there too.

Found by reading the files, so a new test of either kind joins the job without editing it.

Usage: windows_tests.py [tests-dir]
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

WINDOWS_ONLY = re.compile(r"""sys\.platform\s*!=\s*["']win32["']|os\.name\s*!=\s*["']nt["']""")
DLL = re.compile(r"\brequire_cc\(")
MARKED = re.compile(r"^WINDOWS_CI\s*=\s*True\b", re.MULTILINE)


def select(tests: Path) -> list[Path]:
    out = []
    for path in sorted(tests.glob("test_*.py")):
        text = path.read_text(encoding="utf-8")
        if DLL.search(text) or WINDOWS_ONLY.search(text) or MARKED.search(text):
            out.append(path)
    return out


def main(argv: list[str]) -> int:
    tests = Path(argv[0]) if argv else Path(__file__).resolve().parents[2] / "tests"
    chosen = select(tests)
    if not chosen:
        print("no Windows tests found", file=sys.stderr)
        return 1
    print("\n".join(p.relative_to(tests.parent).as_posix() for p in chosen))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
