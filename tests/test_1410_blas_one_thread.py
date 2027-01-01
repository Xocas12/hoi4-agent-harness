"""#1410: numpy's BLAS is asked for one thread before numpy is loaded, on every way in.

OpenBLAS, which numpy's wheels bring, sets aside about 32 MB for every thread it may use at
the moment it is loaded: 480 MB of committed memory per process on a PC with 16 logical
processors, in every responder, save worker, session and overlay, none of which calls BLAS.
The package now gives ``OPENBLAS_NUM_THREADS`` the value ``1`` first thing
(``blas_threads.limit``), unless the variable has a value already.

Every test here starts a fresh interpreter: the variable counts only at the moment numpy is
loaded, and this process imported the harness long ago. The child puts a watcher at the head
of ``sys.meta_path`` that notes what the variable held whenever something asked for ``numpy``,
and then imports the modules under test. The note is what OpenBLAS reads, and it is there with
or without numpy installed. The last test reads the process's own private bytes on Windows,
which is the number the issue is about.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
PACKAGE = SRC / "hoi4_harness"
ENV = "OPENBLAS_NUM_THREADS"
#: The module that loads numpy where it is imported, for the save's brace index: every
#: process that reads a save goes through it.
SAVE_INDEX = "hoi4_harness.adapters.saveindex"
#: The ways into the harness that are a process of their own. The responder (``baked``),
#: play-ai and the chat overlay run through ``cli``; the others are children a session starts.
ENTRY_POINTS = ("hoi4_harness.cli", "hoi4_harness.save_worker", "hoi4_harness.hoi4_mcp",
                "hoi4_harness.start_warmup", "hoi4_harness.overlay_standin")
#: Private bytes a process may have after it imported the save reader, numpy included. It has
#: some 25 MB with one BLAS thread; every thread more is 32 MB, so four make it 120.
BOUND_MB = 100

IMPORTS_NUMPY = re.compile(r"^[ \t]*(?:import numpy\b|from numpy\b)", re.M)

WATCH = r'''
import importlib, json, os, sys

ENV = "OPENBLAS_NUM_THREADS"
seen = []


class Watch:
    """Notes what ENV held whenever numpy was asked for. It finds nothing itself."""

    @staticmethod
    def find_spec(name, path=None, target=None):
        if name == "numpy":
            seen.append(os.environ.get(ENV))
        return None


sys.meta_path.insert(0, Watch)
for name in sys.argv[1:]:
    importlib.import_module(name)
print("\n" + json.dumps({"at_numpy": seen, "after": os.environ.get(ENV),
                         "numpy": "numpy" in sys.modules}))
'''

MEASURE = r'''
import ctypes, json, os, sys
from ctypes import wintypes

import hoi4_harness.adapters.savegame          # the save reader: numpy comes with its index


class Counters(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t)]


kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)
kernel32.GetCurrentProcess.restype = wintypes.HANDLE
psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
counters = Counters()
counters.cb = ctypes.sizeof(Counters)
if not psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
    raise OSError(ctypes.get_last_error(), "GetProcessMemoryInfo")
print("\n" + json.dumps({"private_mb": round(counters.PagefileUsage / 2 ** 20, 1),
                         "numpy": "numpy" in sys.modules,
                         "asked": os.environ.get("OPENBLAS_NUM_THREADS")}))
'''


def child(code: str, *argv: str, given: str | None = None) -> dict:
    """What a fresh interpreter printed last, as JSON. ``given``: the value the variable has
    in its environment before it starts (None: it is not there at all)."""
    env = {name: value for name, value in os.environ.items() if name != ENV}
    if given is not None:
        env[ENV] = given
    env["PYTHONPATH"] = str(SRC) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    done = subprocess.run([sys.executable, "-c", code, *argv], env=env, capture_output=True,
                          text=True, timeout=300)
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def numpy_importers() -> list[str]:
    """Every module of the harness with an ``import numpy`` in it, as a dotted name."""
    found = []
    for path in sorted(PACKAGE.rglob("*.py")):
        if IMPORTS_NUMPY.search(path.read_text(encoding="utf-8")):
            parts = list(path.relative_to(SRC).with_suffix("").parts)
            if parts[-1] == "__init__":
                parts.pop()
            found.append(".".join(parts))
    return found


def test_1410_the_scan_finds_the_modules_that_import_numpy():
    assert SAVE_INDEX in numpy_importers()


@pytest.mark.parametrize("entry", ENTRY_POINTS)
def test_1410_every_entry_point_has_one_blas_thread_asked_for_before_numpy_loads(entry):
    # the entry point, and then the module that loads numpy once the process reads a save
    got = child(WATCH, entry, SAVE_INDEX)
    assert got["after"] == "1", got
    assert got["at_numpy"], "nothing asked for numpy: the watcher has seen no import to judge"
    assert set(got["at_numpy"]) == {"1"}, got


@pytest.mark.parametrize("module", numpy_importers())
def test_1410_every_module_that_imports_numpy_finds_one_thread_asked_for(module):
    got = child(WATCH, module)
    assert got["after"] == "1", got
    assert set(got["at_numpy"]) <= {"1"}, got
    if module == SAVE_INDEX:
        assert got["at_numpy"], "the save index loads numpy where it is imported"


@pytest.mark.parametrize("entry", ("hoi4_harness.cli", "hoi4_harness.save_worker", SAVE_INDEX))
def test_1410_a_value_the_user_gave_the_variable_stands(entry):
    got = child(WATCH, entry, SAVE_INDEX, given="4")
    assert got["after"] == "4", got
    assert got["at_numpy"] and set(got["at_numpy"]) == {"4"}, got


def test_1410_limit_sets_the_variable_only_where_it_has_no_value():
    from hoi4_harness import blas_threads

    unset: dict[str, str] = {}
    assert blas_threads.limit(unset) is True
    assert unset == {ENV: "1"}
    given = {ENV: "8"}
    assert blas_threads.limit(given) is False
    assert given == {ENV: "8"}
    blank = {ENV: " "}
    assert blas_threads.limit(blank) is True
    assert blank == {ENV: "1"}
    assert blas_threads.ENV == ENV


@pytest.mark.skipif(sys.platform != "win32", reason="private bytes are read from Windows' process counters")
def test_1410_a_process_that_loaded_the_save_reader_commits_no_thread_buffers():
    if importlib.util.find_spec("numpy") is None:
        pytest.skip("numpy is not installed: nothing loads OpenBLAS")
    cpus = os.cpu_count() or 1
    if cpus < 4:
        pytest.skip(f"{cpus} logical processors: the buffers of so few threads stay under the bound")
    lean = child(MEASURE)
    assert lean["numpy"] and lean["asked"] == "1", lean
    assert lean["private_mb"] < BOUND_MB, (
        f"{lean['private_mb']} MB of private bytes after the save reader was imported "
        f"({cpus} logical processors): the BLAS thread buffers are back")
    # What the bound is there to catch, on this machine: a thread per processor, which is
    # what OpenBLAS takes when nobody says, and what a user may still ask for.
    full = child(MEASURE, given=str(cpus))
    assert full["asked"] == str(cpus), full
    if full["private_mb"] - lean["private_mb"] < 16 * (cpus - 1):
        pytest.skip(f"this numpy sets no buffer aside per BLAS thread ({lean['private_mb']} MB with "
                    f"one thread, {full['private_mb']} MB with {cpus}): nothing for the bound to catch")
