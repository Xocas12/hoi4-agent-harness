"""The C compiler the command DLL's tests build with (#685).

`require_cc()` returns the llvm-mingw clang (LLMB_CC, else clang on PATH). Without one a test
skips on a developer's machine, but FAILS under CI (CI=true): the Windows job installs the
toolchain, so a missing compiler there is a broken job, not a reason to pass green.
"""

from __future__ import annotations

import os
import shutil

import pytest


def find_cc() -> str | None:
    for cand in (os.environ.get("LLMB_CC"), "clang"):
        if cand and shutil.which(cand):
            return shutil.which(cand)
    return None


def under_ci() -> bool:
    return os.environ.get("CI", "").strip().lower() in ("1", "true", "yes")


def require_cc() -> str:
    cc = find_cc()
    if cc is not None:
        return cc
    if under_ci():
        pytest.fail("no C compiler under CI: the Windows job sets LLMB_CC to the llvm-mingw clang")
    pytest.skip("no C compiler (set LLMB_CC to the llvm-mingw clang)")
